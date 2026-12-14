"""Fixing a staged result before review (US-11) against real Postgres: the fields change, the
problems are found again, the edit is audited, and whoever edited a row can't verify it."""

from datetime import date
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import (
    InvalidInputError,
    InvalidTransitionError,
    NotAllowedError,
    SelfVerificationError,
    StagedEdit,
    StagedResult,
)
from abtal.platform.auth import Principal
from abtal.platform.db import Database
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry
from tests.integration.test_curation import (
    BAD,
    CURATOR,
    EDITOR,
    NOUR,
    OTHER_EDITOR,
    imported,
)
from tests.integration.test_curation import catalog as catalog  # noqa: PLC0414 (fixture)
from tests.integration.test_curation import nour as nour  # noqa: PLC0414 (fixture)
from tests.integration.test_curation import plugins as plugins  # noqa: PLC0414 (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NOBODY = Principal("kc-fan", "fan", frozenset())


async def edit(
    db: Database, plugins: PluginRegistry, staged: StagedResult, change: StagedEdit,
    by: Principal = CURATOR,
) -> StagedResult:  # fmt: skip
    async with unit_of_work(db) as uow:
        return await curation.edit_staged(uow, plugins, staged.id, change, by)


async def test_fixing_a_row_clears_its_problems(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [bad] = await imported(db, plugins, BAD)
    assert bad.validation_errors  # a quarter-finalist can't have won five matches

    fixed = await edit(
        db, plugins, bad, StagedEdit(payload={"placement_round": "QF", "matches_won": 2})
    )

    assert fixed.validation_errors == ()
    assert fixed.edited_by == (CURATOR.subject,)
    async with unit_of_work(db) as uow:
        stored = await curation.get_staged(uow, bad.id, CURATOR)
        [*_, entry] = await curation_repo.audit_entries(uow.session, "staged_result", bad.id)
    assert stored == fixed
    assert entry["action"] == "staged_result.edited"
    assert entry["before"]["payload"]["matches_won"] == 5
    assert entry["after"]["payload"]["matches_won"] == 2


async def test_an_edit_that_breaks_a_row_lists_the_new_problems(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [row] = await imported(db, plugins, NOUR)

    broken = await edit(
        db, plugins, row, StagedEdit(category_key="u11_women", event_date=date(2026, 10, 15))
    )

    assert [issue.pointer for issue in broken.validation_errors] == ["/category"]
    assert broken.event_date == date(2026, 10, 15)


async def test_whoever_edited_a_row_cannot_verify_it(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    [row] = await imported(db, plugins, NOUR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, row.id, nour, CURATOR)
    await edit(db, plugins, row, StagedEdit(rank=1), by=EDITOR)

    with pytest.raises(SelfVerificationError, match="edited by you"):
        async with unit_of_work(db) as uow:
            await curation.verify(uow, row.id, EDITOR)
    async with unit_of_work(db) as uow:
        verified = await curation.verify(uow, row.id, OTHER_EDITOR)
    assert verified.verified_by == OTHER_EDITOR.subject


async def test_the_database_refuses_a_verifier_who_edited(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [row] = await imported(db, plugins, NOUR)
    await edit(db, plugins, row, StagedEdit(rank=1), by=EDITOR)

    with pytest.raises(IntegrityError, match="four_eyes_after_edits"):
        async with db.engine.begin() as connection:
            await connection.execute(
                text(
                    "UPDATE staged_result SET review_status = 'verified', verified_by = :who "
                    "WHERE id = :id"
                ),
                {"who": EDITOR.subject, "id": row.id},
            )


async def test_only_pending_rows_are_edited_by_curators_with_a_change(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    [row] = await imported(db, plugins, NOUR)

    with pytest.raises(NotAllowedError):
        await edit(db, plugins, row, StagedEdit(rank=2), by=NOBODY)
    with pytest.raises(InvalidInputError):
        await edit(db, plugins, row, StagedEdit())
    async with unit_of_work(db) as uow:
        await curation.reject(uow, row.id, "duplicate row", EDITOR)
    with pytest.raises(InvalidTransitionError):
        await edit(db, plugins, row, StagedEdit(rank=2))
