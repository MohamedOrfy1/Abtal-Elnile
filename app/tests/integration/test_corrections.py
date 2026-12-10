"""Corrections and retractions against real Postgres (US-15): a correction supersedes, a retraction
withdraws with a reason, rankings follow, and the database refuses anything else."""

from dataclasses import replace
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import repository as competitions_repo
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import InvalidInputError, NotAllowedError
from abtal.modules.rankings import service as rankings
from abtal.modules.rankings.api.consumers import RankingsConsumer
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.events import Actor, EventEnvelope
from abtal.platform.ids import new_id
from abtal.platform.outbox import envelope_from_row, outbox
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import CompetitionLevel, RankingKey
from abtal.sports.registry import PluginRegistry, load_registry
from tests.contract.events.contracts import assert_matches_contract

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EDITOR = Principal("kc-editor", "editor", frozenset({Role.EDITOR, Role.CURATOR}))
CURATOR = Principal("kc-curator", "curator", frozenset({Role.CURATOR}))
SYSTEM = Actor.system("test")
FREE_100 = RankingKey("swimming", "100_free_lcm", "senior_women", "2026")


def swim(time_ms: int) -> dict[str, Any]:
    return {"status": "ok", "time_ms": time_ms, "pool_length_m": 50}


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def swimmers(db: Database, plugins: PluginRegistry) -> dict[str, UUID]:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
        found = {}
        for name in ("Farida", "Hana"):
            new = athletes.NewAthlete(
                athletes.AthleteNames(given_en=name, family_en="Test"), athletes.AthleteGender.WOMEN
            )
            found[name] = (await athletes.register_athlete(uow, new, SYSTEM)).id
    return found


async def publish(
    db: Database, plugins: PluginRegistry, athlete_id: UUID, time_ms: int, rank: int = 1
) -> competitions.Result:
    on = date(2026, 5, 1)
    async with unit_of_work(db) as uow:
        meet = await competitions.find_or_create_competition(
            uow,
            competitions.NewCompetition("swimming", "Nationals", CompetitionLevel.NATIONAL, on, on),
            SYSTEM,
        )
        event = await competitions.find_or_create_event(
            uow,
            meet.id,
            competitions.NewEvent("100_free_lcm", "senior_women", competitions.Round.FINAL, on),
            SYSTEM,
        )
        return await competitions.publish_result(
            uow,
            plugins,
            competitions.NewResult(
                event.id, athlete_id, rank, swim(time_ms), 1, "https://example.org/nationals"
            ),
            SYSTEM,
        )


async def correct(
    db: Database,
    plugins: PluginRegistry,
    result_id: UUID,
    payload: dict[str, Any],
    *,
    rank: int | None = 1,
    by: Principal = EDITOR,
) -> competitions.Result:
    async with unit_of_work(db) as uow:
        return await curation.correct_result(
            uow,
            plugins,
            result_id,
            correction=competitions.ResultCorrection(rank, payload),
            reason="timing system misread",
            principal=by,
        )


async def retract(
    db: Database, plugins: PluginRegistry, result_id: UUID, by: Principal = EDITOR
) -> competitions.Result:
    async with unit_of_work(db) as uow:
        return await curation.retract_result(uow, plugins, result_id, "doping case", by)


async def get(db: Database, result_id: UUID) -> competitions.Result:
    async with unit_of_work(db) as uow:
        found = await competitions.get_result(uow, result_id)
    assert found is not None
    return found


async def events(db: Database, event_type: str) -> list[EventEnvelope]:
    async with db.engine.connect() as connection:
        rows = (await connection.execute(select(outbox).order_by(outbox.c.id))).mappings().all()
    found = [envelope_from_row(row) for row in rows]
    for event in found:
        assert_matches_contract(event)
    return [event for event in found if event.event_type == event_type]


# ---------------------------------------------------------------- corrections


async def test_a_correction_supersedes_the_result(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)

    corrected = await correct(db, plugins, original.id, swim(49_800))

    old = await get(db, original.id)
    assert old.status is competitions.ResultStatus.SUPERSEDED
    assert old.payload == swim(50_120)  # what it said is kept, untouched
    assert (corrected.supersedes_id, corrected.event_id, corrected.athlete_id) == (
        original.id,
        original.event_id,
        original.athlete_id,
    )
    assert corrected.performance is not None
    assert corrected.performance.value == 49_800
    [event] = await events(db, "result.corrected.v1")
    assert event.payload["old_result_id"] == str(original.id)
    assert event.payload["new_result_id"] == str(corrected.id)
    assert event.payload["ranking_keys"][0]["season"] == "2026"
    async with unit_of_work(db) as uow:
        [entry] = await curation_repo.audit_entries(uow.session, "result", original.id)
    assert entry["action"] == "result.corrected"
    assert entry["after"]["reason"] == "timing system misread"


async def test_rankings_follow_a_correction(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    await publish(db, plugins, swimmers["Farida"], 48_950)
    hana = await publish(db, plugins, swimmers["Hana"], 50_120, rank=2)
    await correct(db, plugins, hana.id, swim(48_700), rank=1)

    [event] = await events(db, "result.corrected.v1")
    async with unit_of_work(db) as uow:
        await RankingsConsumer(plugins).handle(event, uow)
    async with unit_of_work(db) as uow:
        rows = await rankings.ranking(uow, FREE_100)

    assert [(row.athlete_id, row.performance.value) for row in rows] == [
        (swimmers["Hana"], 48_700),
        (swimmers["Farida"], 48_950),
    ]


async def test_corrections_form_a_chain(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    first = await publish(db, plugins, swimmers["Hana"], 50_120)
    second = await correct(db, plugins, first.id, swim(49_800))

    with pytest.raises(competitions.ResultNotPublishedError, match="superseded"):
        await correct(db, plugins, first.id, swim(49_700))
    third = await correct(db, plugins, second.id, swim(49_700))

    assert third.supersedes_id == second.id
    assert (await get(db, second.id)).status is competitions.ResultStatus.SUPERSEDED


@pytest.mark.parametrize(
    ("payload", "rank", "match"),
    [
        (swim(50_120), 1, "must change"),
        ({"status": "ok", "time_ms": 49_000, "pool_length_m": 25}, 1, "pool"),
        (swim(49_000), 0, "placing"),
    ],
)
async def test_a_correction_must_be_a_valid_change(
    db: Database,
    plugins: PluginRegistry,
    swimmers: dict[str, UUID],
    *,
    payload: dict[str, Any],
    rank: int,
    match: str,
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)

    with pytest.raises(competitions.InvalidResultError, match=match):
        await correct(db, plugins, original.id, payload, rank=rank)
    assert (await get(db, original.id)).status is competitions.ResultStatus.PUBLISHED


async def test_a_swim_corrected_to_a_disqualification_leaves_the_ranking(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)
    dq = {"status": "dq", "time_ms": 50_120, "pool_length_m": 50}

    corrected = await correct(db, plugins, original.id, dq, rank=None)

    [event] = await events(db, "result.corrected.v1")
    assert corrected.performance is None
    assert len(event.payload["ranking_keys"]) == 1  # the old swim was ranked: rebuild it
    async with unit_of_work(db) as uow:
        await rankings.rebuild_ranking(uow, plugins, FREE_100)
    async with unit_of_work(db) as uow:
        assert await rankings.ranking(uow, FREE_100) == []


# ---------------------------------------------------------------- retractions


async def test_a_retraction_withdraws_the_result_with_its_reason(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)

    retracted = await retract(db, plugins, original.id)

    stored = await get(db, original.id)
    assert (stored.status, stored.retraction_reason) == (
        competitions.ResultStatus.RETRACTED,
        "doping case",
    )
    assert retracted == stored
    [event] = await events(db, "result.retracted.v1")
    assert (event.payload["result_id"], event.payload["reason"]) == (
        str(original.id),
        "doping case",
    )
    with pytest.raises(competitions.ResultNotPublishedError, match="retracted"):
        await retract(db, plugins, original.id)
    with pytest.raises(competitions.ResultNotPublishedError):
        await correct(db, plugins, original.id, swim(49_000))


# ---------------------------------------------------------------- rules nobody can skip


async def test_only_editors_correct_or_retract_and_always_say_why(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)

    with pytest.raises(NotAllowedError):
        await correct(db, plugins, original.id, swim(49_000), by=CURATOR)
    with pytest.raises(NotAllowedError):
        await retract(db, plugins, original.id, by=CURATOR)
    with pytest.raises(InvalidInputError, match="reason"):
        async with unit_of_work(db) as uow:
            await curation.retract_result(uow, plugins, original.id, "  ", EDITOR)
    assert (await get(db, original.id)).status is competitions.ResultStatus.PUBLISHED


async def test_the_database_keeps_one_correction_per_result(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)
    corrected = await correct(db, plugins, original.id, swim(49_800))

    with pytest.raises(IntegrityError, match="uq_result_supersedes_id"):
        async with unit_of_work(db) as uow:
            await competitions_repo.insert_result(uow.session, replace(corrected, id=new_id()))


async def test_a_retraction_reason_cannot_be_rewritten(
    db: Database, plugins: PluginRegistry, swimmers: dict[str, UUID]
) -> None:
    original = await publish(db, plugins, swimmers["Hana"], 50_120)
    await retract(db, plugins, original.id)

    with pytest.raises(IntegrityError, match="set once"):
        async with db.engine.begin() as connection:
            await connection.execute(
                text("UPDATE result SET retraction_reason = 'oops' WHERE id = :id"),
                {"id": original.id},
            )
