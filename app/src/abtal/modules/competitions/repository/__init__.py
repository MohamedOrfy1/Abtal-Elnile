"""Competitions storage: the sport catalog, competitions and their events.

The catalog tables (sport, discipline, category) mirror the sport plug-ins and are written only by
the catalog sync. Foreign keys make sure an event uses a discipline and category of its sport.
"""

from collections.abc import Iterable
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    RowMapping,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.modules.competitions.domain import Competition, CompetitionLevel, Event, Round
from abtal.platform.db import metadata, timestamps
from abtal.platform.ids import new_id
from abtal.sports.contracts import CategorySpec, DisciplineSpec

sport = Table(
    "sport",
    metadata,
    Column("key", Text, primary_key=True),
    Column("name_ar", Text, nullable=False),
    Column("name_en", Text, nullable=False),
    Column("plugin_version", Text, nullable=False),
    *timestamps(),
)

discipline = Table(
    "discipline",
    metadata,
    Column("sport_key", Text, ForeignKey("sport.key"), primary_key=True),
    Column("key", Text, primary_key=True),
    Column("name_ar", Text, nullable=False),
    Column("name_en", Text, nullable=False),
    *timestamps(),
)

category = Table(
    "category",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("sport_key", Text, ForeignKey("sport.key"), nullable=False),
    Column("key", Text, nullable=False),
    Column("name_ar", Text, nullable=False),
    Column("name_en", Text, nullable=False),
    Column("gender", Text, nullable=False),
    Column("age_group", Text, nullable=False),
    Column("weight_class", Text),
    *timestamps(),
    UniqueConstraint("sport_key", "key"),
    UniqueConstraint("id", "sport_key"),  # lets event prove its category is of the event's sport
    CheckConstraint("gender IN ('m', 'f', 'mixed')", name="gender"),
)

competition = Table(
    "competition",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("sport_key", Text, ForeignKey("sport.key"), nullable=False, index=True),
    Column("name_ar", Text),
    Column("name_en", Text, nullable=False),
    Column("level", Text, nullable=False),
    Column("start_date", Date, nullable=False),
    Column("end_date", Date, nullable=False),
    Column("city", Text),
    Column("country", Text, nullable=False),
    *timestamps(),
    CheckConstraint("level IN ('local', 'national', 'continental', 'world')", name="level"),
    CheckConstraint("end_date >= start_date", name="dates"),
    CheckConstraint("country ~ '^[A-Z]{3}$'", name="country_code"),
    UniqueConstraint("id", "sport_key"),
)

event = Table(
    "event",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("competition_id", Uuid, nullable=False, index=True),
    Column("sport_key", Text, nullable=False),
    Column("discipline_key", Text, nullable=False),
    Column("category_id", Uuid, nullable=False),
    Column("round", Text, nullable=False),
    Column("event_date", Date, nullable=False),
    *timestamps(),
    # Three composite keys: the event's discipline and category belong to its competition's sport.
    ForeignKeyConstraint(
        ["competition_id", "sport_key"],
        ["competition.id", "competition.sport_key"],
        name="fk_event_competition",
    ),
    ForeignKeyConstraint(
        ["sport_key", "discipline_key"],
        ["discipline.sport_key", "discipline.key"],
        name="fk_event_discipline",
    ),
    ForeignKeyConstraint(
        ["category_id", "sport_key"],
        ["category.id", "category.sport_key"],
        name="fk_event_category",
    ),
    CheckConstraint("round IN ('heat', 'semi', 'final', 'draw')", name="round"),
)


# ---------------------------------------------------------------- catalog


async def upsert_sport(
    session: AsyncSession, key: str, name_ar: str, name_en: str, version: str
) -> None:
    statement = insert(sport).values(
        key=key, name_ar=name_ar, name_en=name_en, plugin_version=version
    )
    await session.execute(
        statement.on_conflict_do_update(
            index_elements=[sport.c.key],
            set_={
                "name_ar": name_ar,
                "name_en": name_en,
                "plugin_version": version,
                "updated_at": func.now(),
            },
        )
    )


async def upsert_disciplines(
    session: AsyncSession, sport_key: str, specs: Iterable[DisciplineSpec]
) -> int:
    rows = [
        {"sport_key": sport_key, "key": s.key, "name_ar": s.name_ar, "name_en": s.name_en}
        for s in specs
    ]
    if rows:
        statement = insert(discipline).values(rows)
        await session.execute(
            statement.on_conflict_do_update(
                index_elements=[discipline.c.sport_key, discipline.c.key],
                set_={
                    "name_ar": statement.excluded.name_ar,
                    "name_en": statement.excluded.name_en,
                    "updated_at": func.now(),
                },
            )
        )
    return len(rows)


async def upsert_categories(
    session: AsyncSession, sport_key: str, specs: Iterable[CategorySpec]
) -> int:
    rows = [
        {
            "id": new_id(),
            "sport_key": sport_key,
            "key": s.key,
            "name_ar": s.name_ar,
            "name_en": s.name_en,
            "gender": s.gender.value,
            "age_group": s.age_group,
            "weight_class": s.weight_class,
        }
        for s in specs
    ]
    if rows:
        statement = insert(category).values(rows)
        await session.execute(
            statement.on_conflict_do_update(  # keeps the existing id: events point at it
                index_elements=[category.c.sport_key, category.c.key],
                set_={
                    col: statement.excluded[col]
                    for col in ("name_ar", "name_en", "gender", "age_group", "weight_class")
                }
                | {"updated_at": func.now()},
            )
        )
    return len(rows)


async def sport_exists(session: AsyncSession, key: str) -> bool:
    return await session.scalar(select(sport.c.key).where(sport.c.key == key)) is not None


async def discipline_exists(session: AsyncSession, sport_key: str, key: str) -> bool:
    found = await session.scalar(
        select(discipline.c.key).where(discipline.c.sport_key == sport_key, discipline.c.key == key)
    )
    return found is not None


async def category_id(session: AsyncSession, sport_key: str, key: str) -> UUID | None:
    found: UUID | None = await session.scalar(
        select(category.c.id).where(category.c.sport_key == sport_key, category.c.key == key)
    )
    return found


# ---------------------------------------------------------------- competitions and events


def _competition(row: RowMapping) -> Competition:
    return Competition(
        id=row["id"],
        sport_key=row["sport_key"],
        name_ar=row["name_ar"],
        name_en=row["name_en"],
        level=CompetitionLevel(row["level"]),
        start_date=row["start_date"],
        end_date=row["end_date"],
        city=row["city"],
        country=row["country"],
    )


async def insert_competition(session: AsyncSession, item: Competition) -> None:
    await session.execute(
        competition.insert().values(
            id=item.id,
            sport_key=item.sport_key,
            name_ar=item.name_ar,
            name_en=item.name_en,
            level=item.level.value,
            start_date=item.start_date,
            end_date=item.end_date,
            city=item.city,
            country=item.country,
        )
    )


async def get_competition(session: AsyncSession, competition_id: UUID) -> Competition | None:
    row = (
        (await session.execute(select(competition).where(competition.c.id == competition_id)))
        .mappings()
        .first()
    )
    return _competition(row) if row else None


async def insert_event(session: AsyncSession, item: Event) -> None:
    await session.execute(
        event.insert().values(
            id=item.id,
            competition_id=item.competition_id,
            sport_key=item.sport_key,
            discipline_key=item.discipline_key,
            category_id=item.category_id,
            round=item.round.value,
            event_date=item.event_date,
        )
    )


async def events_of(session: AsyncSession, competition_id: UUID) -> list[Event]:
    rows = await session.execute(
        select(event)
        .where(event.c.competition_id == competition_id)
        .order_by(event.c.event_date, event.c.id)
    )
    return [
        Event(
            row["id"],
            row["competition_id"],
            row["sport_key"],
            row["discipline_key"],
            row["category_id"],
            Round(row["round"]),
            row["event_date"],
        )
        for row in rows.mappings()
    ]
