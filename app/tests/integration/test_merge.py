"""Merging a duplicate athlete (US-13) against real Postgres: the survivor takes the results (as
corrections, never edits), the source IDs, the names and the affiliations; the duplicate redirects;
rankings follow; only editors merge, always saying why."""

from datetime import date
from uuid import UUID

import pytest

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import InvalidInputError, NotAllowedError, StagedFilter
from abtal.modules.rankings import service as rankings
from abtal.modules.rankings.api.consumers import RankingsConsumer
from abtal.platform.auth import Principal
from abtal.platform.db import Database
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.integration.test_corrections import (
    CURATOR,
    EDITOR,
    FREE_100,
    SYSTEM,
    events,
    get,
    publish,
)
from tests.integration.test_curation import NOUR, imported

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def pair(db: Database, plugins: PluginRegistry) -> tuple[UUID, UUID]:
    """The same swimmer twice: "Farida Osman", and "Fareeda Osman" from an import."""
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
        ids = []
        for given, born in (("Farida", None), ("Fareeda", date(1995, 1, 18))):
            new = athletes.NewAthlete(
                athletes.AthleteNames(given_en=given, family_en="Osman"),
                athletes.AthleteGender.WOMEN,
                born,
            )
            ids.append((await athletes.register_athlete(uow, new, SYSTEM)).id)
    return ids[1], ids[0]  # (duplicate, survivor)


async def merge(
    db: Database, plugins: PluginRegistry, duplicate: UUID, survivor: UUID, by: Principal = EDITOR
) -> curation.MergeOutcome:
    async with unit_of_work(db) as uow:
        return await curation.merge_athletes(
            uow, plugins, duplicate, survivor, reason="same swimmer, two spellings", principal=by
        )


async def test_the_survivor_takes_the_duplicates_results_as_corrections(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    result = await publish(db, plugins, duplicate, 49_900)

    outcome = await merge(db, plugins, duplicate, survivor)

    old = await get(db, result.id)
    assert old.status.value == "superseded"
    assert old.athlete_id == duplicate  # what it said is kept
    [event] = await events(db, "result.corrected.v1")
    moved = await get(db, UUID(event.payload["new_result_id"]))
    assert (moved.athlete_id, moved.supersedes_id, moved.payload) == (
        survivor,
        result.id,
        result.payload,
    )
    assert set(event.payload["athlete_ids"]) == {str(duplicate), str(survivor)}
    assert outcome.results_moved == 1
    [merged] = await events(db, "athlete.merged.v1")
    assert merged.payload == {"from_athlete_id": str(duplicate), "into_athlete_id": str(survivor)}


async def test_rankings_follow_a_merge(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    await publish(db, plugins, survivor, 50_300)
    await publish(db, plugins, duplicate, 49_900)
    await merge(db, plugins, duplicate, survivor)

    async with unit_of_work(db) as uow:
        for event in await events(db, "result.corrected.v1"):
            await RankingsConsumer(plugins).handle(event, uow)
        rows = await rankings.ranking(uow, FREE_100)

    assert [(row.athlete_id, row.performance.value) for row in rows] == [(survivor, 49_900)]


async def test_the_duplicate_redirects_and_its_identity_moves_over(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    async with unit_of_work(db) as uow:
        await athletes.link_external_id(uow, duplicate, "uipm", "fareeda-osman")

    await merge(db, plugins, duplicate, survivor)

    async with unit_of_work(db) as uow:
        gone = await athletes.get_athlete(uow, duplicate)
        kept = await athletes.get_athlete(uow, survivor)
        owner = await athletes.athlete_by_external_id(uow, "uipm", "fareeda-osman")
        names = await athletes.alias_names(uow, survivor)
        [entry] = await curation_repo.audit_entries(uow.session, "athlete", duplicate)
    assert (gone.status, gone.merged_into_id) == (athletes.AthleteStatus.MERGED, survivor)
    assert owner == survivor
    assert "Fareeda Osman" in names
    assert kept.birth_date == date(1995, 1, 18)  # the survivor lacked it
    assert entry["after"]["reason"] == "same swimmer, two spellings"


async def test_rows_under_review_follow_the_survivor(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    [row] = await imported(db, plugins, NOUR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, row.id, duplicate, CURATOR)

    outcome = await merge(db, plugins, duplicate, survivor)

    async with unit_of_work(db) as uow:
        [after] = await curation.list_staged(uow, StagedFilter(), CURATOR, limit=5)
    assert after.athlete_id == survivor
    assert outcome.staged_moved == 1


async def test_a_merged_athlete_cannot_be_merged_or_matched_again(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    await merge(db, plugins, duplicate, survivor)

    with pytest.raises(athletes.AthleteMergedError):
        await merge(db, plugins, duplicate, survivor)


async def test_merging_needs_an_editor_a_reason_and_two_athletes_of_one_gender(
    db: Database, plugins: PluginRegistry, pair: tuple[UUID, UUID]
) -> None:
    duplicate, survivor = pair
    async with unit_of_work(db) as uow:
        man = await athletes.register_athlete(
            uow,
            athletes.NewAthlete(
                athletes.AthleteNames(given_en="Omar", family_en="Osman"),
                athletes.AthleteGender.MEN,
            ),
            SYSTEM,
        )

    with pytest.raises(NotAllowedError):
        await merge(db, plugins, duplicate, survivor, by=CURATOR)
    with pytest.raises(athletes.InvalidAthleteError, match="themselves"):
        await merge(db, plugins, survivor, survivor)
    with pytest.raises(athletes.InvalidAthleteError, match="genders"):
        await merge(db, plugins, duplicate, man.id)
    with pytest.raises(InvalidInputError):
        async with unit_of_work(db) as uow:
            await curation.merge_athletes(
                uow, plugins, duplicate, survivor, reason="  ", principal=EDITOR
            )
