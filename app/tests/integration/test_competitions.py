"""The competitions module against real Postgres: the sport catalog from the plug-ins,
competitions, their events, and the competition.updated.v1 events they record."""

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from abtal.modules.competitions import repository as repo
from abtal.modules.competitions import service as competitions
from abtal.modules.competitions.domain import (
    CatalogCounts,
    Competition,
    CompetitionLevel,
    CompetitionNotFoundError,
    Event,
    InvalidCompetitionError,
    NewCompetition,
    NewEvent,
    Round,
    UnknownInCatalogError,
)
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.ids import new_id
from abtal.platform.outbox import envelope_from_row, outbox
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.contract.events.contracts import assert_matches_contract

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CURATOR = Actor(type="user", id="kc-curator-1", role="curator")
CAIRO_OPEN = NewCompetition(
    "squash",
    "CIB Cairo Open",
    CompetitionLevel.WORLD,
    date(2026, 11, 2),
    date(2026, 11, 8),
    "بطولة القاهرة",
    "Cairo",
)


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def catalog(db: Database, plugins: PluginRegistry) -> CatalogCounts:
    async with unit_of_work(db) as uow:
        return await competitions.sync_catalog(uow, plugins)


async def create(db: Database, new: NewCompetition = CAIRO_OPEN) -> Competition:
    async with unit_of_work(db) as uow:
        return await competitions.create_competition(uow, new, CURATOR)


async def add(db: Database, competition_id: object, new: NewEvent) -> Event:
    async with unit_of_work(db) as uow:
        return await competitions.add_event(uow, competition_id, new, CURATOR)  # type: ignore[arg-type]


async def event_payloads(db: Database) -> list[dict[str, object]]:
    async with db.engine.connect() as connection:
        rows = (await connection.execute(select(outbox).order_by(outbox.c.id))).mappings().all()
    for row in rows:
        assert_matches_contract(envelope_from_row(row))
    return [row["payload"] for row in rows]


async def test_the_catalog_mirrors_the_installed_plugins(
    db: Database, catalog: CatalogCounts, plugins: PluginRegistry
) -> None:
    async with db.engine.connect() as connection:
        sports = (await connection.execute(select(repo.sport))).mappings().all()
        category_ids = set(await connection.scalars(select(repo.category.c.id)))
    async with unit_of_work(db) as uow:
        again = await competitions.sync_catalog(uow, plugins)
    async with db.engine.connect() as connection:
        category_ids_after = set(await connection.scalars(select(repo.category.c.id)))

    assert catalog == CatalogCounts(sports=4, disciplines=48, categories=30)
    assert {(s["key"], s["name_en"], s["plugin_version"]) for s in sports} == {
        ("fencing", "Fencing", "0.1.0"),
        ("pentathlon", "Modern pentathlon", "0.1.0"),
        ("squash", "Squash", "0.1.0"),
        ("swimming", "Swimming", "0.1.0"),
    }
    assert again == catalog
    assert category_ids_after == category_ids  # re-syncing keeps the IDs events point at


async def test_a_competition_and_its_draws(db: Database, catalog: CatalogCounts) -> None:
    cairo = await create(db)
    women = await add(
        db, cairo.id, NewEvent("singles", "senior_women", Round.DRAW, date(2026, 11, 2))
    )
    men = await add(db, cairo.id, NewEvent("singles", "senior_men", Round.DRAW, date(2026, 11, 2)))

    async with unit_of_work(db) as uow:
        found = await competitions.get_competition(uow, cairo.id)
        listed = await competitions.events_of(uow, cairo.id)
    assert found == cairo
    assert {e.id for e in listed} == {women.id, men.id}
    assert await event_payloads(db) == [{"competition_id": str(cairo.id)}] * 3


@pytest.mark.parametrize(
    ("new", "error", "match"),
    [
        (
            NewCompetition(
                "chess", "Open", CompetitionLevel.LOCAL, date(2026, 1, 1), date(2026, 1, 2)
            ),
            UnknownInCatalogError,
            "chess",
        ),
        (
            NewCompetition(
                "squash", "Open", CompetitionLevel.LOCAL, date(2026, 1, 2), date(2026, 1, 1)
            ),
            InvalidCompetitionError,
            "end_date",
        ),
        (
            NewCompetition(
                "squash", " ", CompetitionLevel.LOCAL, date(2026, 1, 1), date(2026, 1, 1)
            ),
            InvalidCompetitionError,
            "name_en",
        ),
        (
            NewCompetition(
                "squash",
                "Open",
                CompetitionLevel.LOCAL,
                date(2026, 1, 1),
                date(2026, 1, 1),
                country="Egypt",
            ),
            InvalidCompetitionError,
            "country",
        ),
    ],
)
async def test_competition_rules(
    db: Database, catalog: CatalogCounts, new: NewCompetition, error: type[Exception], match: str
) -> None:
    with pytest.raises(error, match=match):
        await create(db, new)
    assert await event_payloads(db) == []


@pytest.mark.parametrize(
    ("new", "error", "match"),
    [
        (
            NewEvent("100_free_lcm", "senior_women", Round.FINAL, date(2026, 11, 3)),
            UnknownInCatalogError,
            "squash has no discipline '100_free_lcm'",
        ),
        (
            NewEvent("singles", "senior_mixed", Round.DRAW, date(2026, 11, 3)),
            UnknownInCatalogError,
            "squash has no category 'senior_mixed'",
        ),
        (
            NewEvent("singles", "senior_women", Round.DRAW, date(2026, 12, 1)),
            InvalidCompetitionError,
            "outside the competition",
        ),
    ],
)
async def test_an_event_must_fit_its_competition(
    db: Database, catalog: CatalogCounts, new: NewEvent, error: type[Exception], match: str
) -> None:
    cairo = await create(db)

    with pytest.raises(error, match=match):
        await add(db, cairo.id, new)


async def test_unknown_competition(db: Database, catalog: CatalogCounts) -> None:
    with pytest.raises(CompetitionNotFoundError):
        await add(db, new_id(), NewEvent("singles", "senior_women", Round.DRAW, date(2026, 11, 3)))


async def test_the_database_keeps_an_event_inside_its_sport(
    db: Database, catalog: CatalogCounts
) -> None:
    cairo = await create(db)
    async with db.engine.connect() as connection:
        swimming_category = await connection.scalar(
            select(repo.category.c.id).where(repo.category.c.sport_key == "swimming").limit(1)
        )
    assert swimming_category is not None
    wrong = Event(
        new_id(), cairo.id, "squash", "singles", swimming_category, Round.DRAW, date(2026, 11, 3)
    )

    with pytest.raises(IntegrityError, match="fk_event_category"):
        async with unit_of_work(db) as uow:
            await repo.insert_event(uow.session, wrong)
