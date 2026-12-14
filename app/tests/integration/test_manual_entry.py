"""Entering one result by hand (US-10) against real Postgres: checked like a CSV row, refused with
every problem when it breaks a rule, staged with suggestions, and still under four eyes."""

from uuid import UUID

import pytest

from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import (
    BatchKind,
    InvalidEntryError,
    InvalidInputError,
    MatchStatus,
    NotAllowedError,
    ReviewStatus,
    SelfVerificationError,
)
from abtal.platform.auth import Principal
from abtal.platform.db import Database
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry
from tests.integration.test_curation import CURATOR, EDITOR, OTHER_EDITOR, SOURCE, events
from tests.integration.test_curation import catalog as catalog  # noqa: PLC0414 (fixture)
from tests.integration.test_curation import nour as nour  # noqa: PLC0414 (fixture)
from tests.integration.test_curation import plugins as plugins  # noqa: PLC0414 (fixture)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NOBODY = Principal("kc-fan", "fan", frozenset())
ROW = {
    "source_url": SOURCE,
    "competition_name_en": "National Championships 2026",
    "event_date": "2026-10-14",
    "discipline": "singles",
    "category": "senior_women",
    "rank": "1",
    "athlete_name_en": "Nour Samy",
    "athlete_birth_date": "2001-03-04",
    "placement_round": "W",
    "matches_won": "5",
}


async def enter(
    db: Database, plugins: PluginRegistry, row: dict[str, str], by: Principal = EDITOR
) -> curation.StagedResult:
    async with unit_of_work(db) as uow:
        return await curation.enter_result(uow, plugins, sport_key="squash", row=row, principal=by)


async def test_an_entered_result_is_staged_with_suggestions(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    staged = await enter(db, plugins, ROW)

    assert staged.review_status is ReviewStatus.PENDING
    assert staged.match_status is MatchStatus.SUGGESTED
    assert staged.candidates[0].athlete_id == nour
    assert staged.external_key.startswith("manual:squash:")
    assert staged.entered_by == EDITOR.subject
    async with unit_of_work(db) as uow:
        batch = await curation.get_batch(uow, staged.batch_id, CURATOR)
        [entry] = await curation_repo.audit_entries(uow.session, "staged_result", staged.id)
    assert (batch.kind, batch.staged_count) == (BatchKind.MANUAL, 1)
    assert entry["action"] == "staged_result.entered"
    [completed] = [e for e in await events(db) if e.event_type == "ingestion.batch_completed.v1"]
    assert completed.payload["source_key"] == "manual"


async def test_whoever_entered_a_result_cannot_verify_it(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    staged = await enter(db, plugins, ROW)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, staged.id, nour, CURATOR)

    with pytest.raises(SelfVerificationError):
        async with unit_of_work(db) as uow:
            await curation.verify(uow, staged.id, EDITOR)
    async with unit_of_work(db) as uow:
        assert (await curation.verify(uow, staged.id, OTHER_EDITOR)).verified_by


async def test_an_entry_that_breaks_a_rule_is_refused_with_every_problem(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    broken = {**ROW, "placement_round": "QF", "event_date": "14/10/2026"}
    del broken["rank"]

    with pytest.raises(InvalidEntryError) as refused:
        await enter(db, plugins, broken)

    pointers = {issue.pointer for issue in refused.value.issues}
    assert {"/event_date", "/rank"} <= pointers
    assert any(pointer.startswith("/payload") for pointer in pointers)
    async with unit_of_work(db) as uow:
        assert await curation.list_staged(uow, curation.StagedFilter(), CURATOR, limit=5) == []


async def test_entering_needs_a_curator_and_a_known_sport(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    with pytest.raises(NotAllowedError):
        await enter(db, plugins, ROW, by=NOBODY)
    with pytest.raises(InvalidInputError, match="sport"):
        async with unit_of_work(db) as uow:
            await curation.enter_result(
                uow, plugins, sport_key="cricket", row=ROW, principal=CURATOR
            )
