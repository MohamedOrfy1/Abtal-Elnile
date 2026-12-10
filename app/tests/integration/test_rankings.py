"""Rankings and records against real Postgres, rebuilt from published results; and the whole path
from publishing through the relay and RabbitMQ to a rebuilt ranking (FR-10)."""

import asyncio
from datetime import date
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.rankings import service as rankings
from abtal.modules.rankings.api.consumers import RankingsConsumer, RecordsConsumer
from abtal.platform.db import Database
from abtal.platform.events import Actor, EventEnvelope, new_event
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import CompetitionLevel, RankingKey
from abtal.sports.registry import PluginRegistry, load_registry
from abtal.workers import create_relay_app, create_worker_app
from tests.integration.helpers import eventually

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EDITOR = Actor(type="user", id="kc-editor", role="editor")
FREE_100 = RankingKey("swimming", "100_free_lcm", "senior_women", "2026")
SQUASH_2026 = RankingKey("squash", "singles", "senior_women", "2026")
FREE_100_RECORD = rankings.RecordKey("swimming", "100_free_lcm", "senior_women")


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def athletes_by_name(db: Database, plugins: PluginRegistry) -> dict[str, UUID]:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
        found = {}
        for name in ("Farida", "Hana", "Nour", "Hania"):
            new = athletes.NewAthlete(
                athletes.AthleteNames(given_en=name, family_en="Test"),
                athletes.AthleteGender.WOMEN,
            )
            found[name] = (await athletes.register_athlete(uow, new, EDITOR)).id
    return found


async def publish(
    db: Database,
    plugins: PluginRegistry,
    athlete_id: UUID,
    on: date,
    payload: dict[str, Any],
    *,
    sport: str = "swimming",
    discipline: str = "100_free_lcm",
    level: CompetitionLevel = CompetitionLevel.NATIONAL,
) -> competitions.Result:
    async with unit_of_work(db) as uow:
        meet = await competitions.find_or_create_competition(
            uow,
            competitions.NewCompetition(sport, f"{level.value} meet {on}", level, on, on),
            EDITOR,
        )
        event = await competitions.find_or_create_event(
            uow,
            meet.id,
            competitions.NewEvent(discipline, "senior_women", competitions.Round.FINAL, on),
            EDITOR,
        )
        return await competitions.publish_result(
            uow,
            plugins,
            competitions.NewResult(event.id, athlete_id, 1, payload, 1, "https://example.org/r"),
            EDITOR,
        )


def swim(time_ms: int) -> dict[str, Any]:
    return {"status": "ok", "time_ms": time_ms, "pool_length_m": 50}


async def ranking_of(db: Database, key: RankingKey) -> list[tuple[int, UUID, float]]:
    async with unit_of_work(db) as uow:
        rows = await rankings.ranking(uow, key)
    return [(row.rank, row.athlete_id, row.performance.value) for row in rows]


async def rebuild(db: Database, plugins: PluginRegistry, key: RankingKey) -> None:
    async with unit_of_work(db) as uow:
        await rankings.rebuild_ranking(uow, plugins, key)


async def retract(db: Database, result_id: UUID) -> None:
    async with db.engine.begin() as connection:  # what a retraction will do: change the status
        await connection.execute(
            text("UPDATE result SET status = 'retracted' WHERE id = :id"), {"id": result_id}
        )


# ---------------------------------------------------------------- rankings


async def test_swimming_ranks_each_swimmers_best_time_in_the_season(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    farida, hana = athletes_by_name["Farida"], athletes_by_name["Hana"]
    await publish(db, plugins, farida, date(2026, 3, 1), swim(52_300))
    best = await publish(db, plugins, farida, date(2026, 5, 1), swim(48_950))
    await publish(db, plugins, hana, date(2026, 5, 1), swim(50_120))
    await publish(db, plugins, hana, date(2025, 7, 1), swim(47_000))  # last season
    await publish(db, plugins, hana, date(2026, 6, 1), {"status": "dnf", "pool_length_m": 50})

    await rebuild(db, plugins, FREE_100)

    assert await ranking_of(db, FREE_100) == [(1, farida, 48_950), (2, hana, 50_120)]
    async with unit_of_work(db) as uow:
        [first, _] = await rankings.ranking(uow, FREE_100)
    assert first.best_result_id == best.id


async def test_squash_ranks_by_the_points_table(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    nour, hania = athletes_by_name["Nour"], athletes_by_name["Hania"]
    squash: dict[str, Any] = {"sport": "squash", "discipline": "singles"}
    world = CompetitionLevel.WORLD
    await publish(db, plugins, nour, date(2026, 2, 1), {"placement_round": "W"}, **squash)
    await publish(
        db, plugins, nour, date(2026, 4, 1), {"placement_round": "SF"}, **squash, level=world
    )
    await publish(
        db, plugins, hania, date(2026, 4, 1), {"placement_round": "F"}, **squash, level=world
    )

    await rebuild(db, plugins, SQUASH_2026)

    # W at national level 100 × 2 + SF at world level 50 × 8 = 600; F at world level 70 × 8 = 560.
    assert await ranking_of(db, SQUASH_2026) == [(1, nour, 600), (2, hania, 560)]


async def test_a_rebuild_replaces_the_ranking_and_drops_retracted_results(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    farida, hana = athletes_by_name["Farida"], athletes_by_name["Hana"]
    fast = await publish(db, plugins, farida, date(2026, 5, 1), swim(48_950))
    await publish(db, plugins, hana, date(2026, 5, 1), swim(50_120))
    await rebuild(db, plugins, FREE_100)
    await rebuild(db, plugins, FREE_100)  # again: same answer

    assert len(await ranking_of(db, FREE_100)) == 2
    await retract(db, fast.id)
    await rebuild(db, plugins, FREE_100)
    assert await ranking_of(db, FREE_100) == [(1, hana, 50_120)]


# ---------------------------------------------------------------- records


async def test_records_keep_their_history_and_the_current_holder(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    farida, hana = athletes_by_name["Farida"], athletes_by_name["Hana"]
    await publish(db, plugins, hana, date(2025, 7, 1), swim(50_000))
    await publish(db, plugins, farida, date(2026, 3, 1), swim(50_000))  # equals: no record
    newest = await publish(db, plugins, farida, date(2026, 5, 1), swim(48_950))

    async with unit_of_work(db) as uow:
        await rankings.rebuild_records(uow, plugins, FREE_100_RECORD)
    async with unit_of_work(db) as uow:
        history = await rankings.records(uow, FREE_100_RECORD)

    assert [(r.athlete_id, r.performance.value, r.is_current) for r in history] == [
        (farida, 48_950, True),
        (hana, 50_000, False),
    ]
    await retract(db, newest.id)
    async with unit_of_work(db) as uow:
        await rankings.rebuild_records(uow, plugins, FREE_100_RECORD)
    async with unit_of_work(db) as uow:
        [current] = await rankings.records(uow, FREE_100_RECORD)
    assert (current.athlete_id, current.is_current) == (hana, True)


async def test_squash_has_no_records(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    key = rankings.RecordKey("squash", "singles", "senior_women")
    await publish(
        db,
        plugins,
        athletes_by_name["Nour"],
        date(2026, 2, 1),
        {"placement_round": "W"},
        sport="squash",
        discipline="singles",
    )

    async with unit_of_work(db) as uow:
        assert await rankings.rebuild_records(uow, plugins, key) == []


async def test_only_one_record_can_be_current(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    await publish(db, plugins, athletes_by_name["Hana"], date(2025, 7, 1), swim(50_000))
    await publish(db, plugins, athletes_by_name["Farida"], date(2026, 5, 1), swim(48_950))
    async with unit_of_work(db) as uow:
        await rankings.rebuild_records(uow, plugins, FREE_100_RECORD)

    with pytest.raises(Exception, match="uq_national_record_current"):
        async with db.engine.begin() as connection:
            await connection.execute(text("UPDATE national_record SET is_current = true"))


# ---------------------------------------------------------------- consumers


async def published_event(db: Database, plugins: PluginRegistry, athlete_id: UUID) -> EventEnvelope:
    created = await publish(db, plugins, athlete_id, date(2026, 5, 1), swim(48_950))
    payload = {
        "result_id": str(created.id),
        "competition_event_id": str(created.event_id),
        "sport_key": "swimming",
        "athlete_ids": [str(athlete_id)],
        "ranking_keys": [
            {
                "sport": "swimming",
                "discipline": "100_free_lcm",
                "category": "senior_women",
                "season": "2026",
            }
        ],
    }
    return new_event(competitions.RESULT_PUBLISHED, payload, EDITOR)


async def test_the_consumers_rebuild_what_the_event_names(
    db: Database, plugins: PluginRegistry, athletes_by_name: dict[str, UUID]
) -> None:
    event = await published_event(db, plugins, athletes_by_name["Farida"])

    async with unit_of_work(db) as uow:
        await RankingsConsumer(plugins).handle(event, uow)
        await RecordsConsumer(plugins).handle(event, uow)
    async with unit_of_work(db) as uow:
        records = await rankings.records(uow, FREE_100_RECORD)

    assert [row[0] for row in await ranking_of(db, FREE_100)] == [1]
    assert [r.is_current for r in records] == [True]
    assert (RankingsConsumer.bindings, RecordsConsumer.bindings) == (("result.#",), ("result.#",))


def test_a_published_result_reaches_the_ranking_through_the_broker(
    monkeypatch: pytest.MonkeyPatch, postgres_url: str, rabbitmq_url: str
) -> None:
    """Publish → outbox → relay → RabbitMQ → rankings.q → worker → ranking_entry, for real."""
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    monkeypatch.setenv("ABTAL_RABBITMQ_URL", rabbitmq_url)
    monkeypatch.setenv("ABTAL_RELAY_POLL_INTERVAL_S", "0.05")
    settings = Settings()
    plugins = load_registry()

    async def prepare() -> UUID:
        database = Database(postgres_url)
        try:
            async with database.engine.begin() as connection:  # start empty, like `db` does
                tables = await connection.scalars(
                    text(
                        "SELECT tablename FROM pg_tables"
                        " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                    )
                )
                await connection.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
            async with unit_of_work(database) as uow:
                await competitions.sync_catalog(uow, plugins)
                new = athletes.NewAthlete(
                    athletes.AthleteNames(given_en="Farida", family_en="Test"),
                    athletes.AthleteGender.WOMEN,
                )
                farida = (await athletes.register_athlete(uow, new, EDITOR)).id
            await publish(database, plugins, farida, date(2026, 5, 1), swim(48_950))
            return farida
        finally:
            await database.dispose()

    async def ranked() -> list[tuple[int, UUID, float]]:
        database = Database(postgres_url)
        try:
            return await ranking_of(database, FREE_100)
        finally:
            await database.dispose()

    with TestClient(create_worker_app(settings)), TestClient(create_relay_app(settings)):
        farida = asyncio.run(prepare())
        rows = asyncio.run(eventually(ranked, timeout_s=20))

    assert rows == [(1, farida, 48_950)]
