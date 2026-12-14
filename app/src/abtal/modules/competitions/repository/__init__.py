"""Competitions storage: the sport catalog, competitions, their events, and results.

The catalog tables (sport, discipline, category) mirror the sport plug-ins and are written only by
the catalog sync. Foreign keys make sure an event uses a discipline and category of its sport.
Published results are immutable: migration 0003 adds a trigger that refuses any change to what a
result says, so only its status can move on (to superseded or retracted).
"""

from collections.abc import Iterable, Mapping
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    RowMapping,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.modules.competitions.domain import (
    Competition,
    CompetitionLevel,
    Event,
    Result,
    ResultStatus,
    Round,
    SourceSnapshot,
)
from abtal.platform.db import metadata, timestamps
from abtal.platform.ids import new_id
from abtal.sports.contracts import (
    CategorySpec,
    Direction,
    DisciplineSpec,
    Performance,
    RankingInput,
)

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

source_document = Table(
    "source_document",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("url", Text),
    Column("r2_key", Text),  # uploads and snapshots, once object storage arrives
    Column("content_hash", Text),
    Column("fetched_at", DateTime(timezone=True)),
    *timestamps(),
    CheckConstraint("kind IN ('url', 'upload', 'snapshot')", name="kind"),
    CheckConstraint("kind <> 'url' OR url IS NOT NULL", name="url_has_url"),
    CheckConstraint("kind = 'url' OR r2_key IS NOT NULL", name="file_has_r2_key"),
    # One row per page: every result found on it points at the same document.
    Index("uq_source_document_url", "url", unique=True, postgresql_where=text("kind = 'url'")),
    # One row per stored copy: the key names the content, so an unchanged page is one document.
    Index(
        "uq_source_document_r2_key",
        "r2_key",
        unique=True,
        postgresql_where=text("kind = 'snapshot'"),
    ),
)

result = Table(
    "result",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("event_id", Uuid, ForeignKey("event.id"), nullable=False, index=True),
    # Shares the athlete's ID, not the athletes module's code (modules share IDs, not calls).
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), nullable=False, index=True),
    Column("rank", Integer),
    Column("payload", JSONB, nullable=False),
    Column("schema_version", Integer, nullable=False),
    # {value, unit, direction}; SQL NULL (not JSON null) when there is none, e.g. a DNF.
    Column("performance", JSONB(none_as_null=True)),
    Column("status", Text, nullable=False),
    Column("supersedes_id", Uuid, ForeignKey("result.id")),
    Column("source_document_id", Uuid, ForeignKey("source_document.id"), nullable=False),
    Column("published_by", Text, nullable=False),
    Column("published_at", DateTime(timezone=True), nullable=False),
    Column("retraction_reason", Text),
    *timestamps(),
    CheckConstraint("status IN ('published', 'superseded', 'retracted')", name="status"),
    CheckConstraint("rank IS NULL OR rank >= 1", name="rank_is_a_placing"),
    CheckConstraint("schema_version >= 1", name="schema_version"),
    CheckConstraint(
        "(status = 'retracted') = (retraction_reason IS NOT NULL)", name="retraction_has_reason"
    ),
    CheckConstraint("supersedes_id <> id", name="supersedes_another"),
    # A result is corrected at most once: its correction is corrected in turn, forming a chain.
    Index(
        "uq_result_supersedes_id",
        "supersedes_id",
        unique=True,
        postgresql_where=text("supersedes_id IS NOT NULL"),
    ),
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


async def age_groups(session: AsyncSession, category_ids: Iterable[UUID]) -> dict[UUID, str]:
    ids = list(set(category_ids))
    if not ids:
        return {}
    rows = await session.execute(
        select(category.c.id, category.c.age_group).where(category.c.id.in_(ids))
    )
    return {row.id: row.age_group for row in rows}


async def category_key(session: AsyncSession, category_id: UUID) -> str:
    key: str = (
        await session.execute(select(category.c.key).where(category.c.id == category_id))
    ).scalar_one()
    return key


async def category_id(session: AsyncSession, sport_key: str, key: str) -> UUID | None:
    found: UUID | None = await session.scalar(
        select(category.c.id).where(category.c.sport_key == sport_key, category.c.key == key)
    )
    return found


# ---------------------------------------------------------------- competitions and events


def _competition(row: Mapping[Any, Any]) -> Competition:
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


async def competitions_named(
    session: AsyncSession, sport_key: str, name_en: str
) -> list[Competition]:
    """Competitions of the sport with this English name, ignoring case; oldest first."""
    rows = await session.execute(
        select(competition)
        .where(
            competition.c.sport_key == sport_key,
            func.lower(competition.c.name_en) == " ".join(name_en.split()).lower(),
        )
        .order_by(competition.c.id)
        .with_for_update()
    )
    return [_competition(row) for row in rows.mappings()]


async def set_competition_dates(
    session: AsyncSession, competition_id: UUID, start_date: date, end_date: date
) -> None:
    await session.execute(
        update(competition)
        .where(competition.c.id == competition_id)
        .values(start_date=start_date, end_date=end_date, updated_at=func.now())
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


def _event(row: Mapping[Any, Any]) -> Event:
    return Event(
        row["id"],
        row["competition_id"],
        row["sport_key"],
        row["discipline_key"],
        row["category_id"],
        Round(row["round"]),
        row["event_date"],
    )


async def events_of(session: AsyncSession, competition_id: UUID) -> list[Event]:
    rows = await session.execute(
        select(event)
        .where(event.c.competition_id == competition_id)
        .order_by(event.c.event_date, event.c.id)
    )
    return [_event(row) for row in rows.mappings()]


async def get_event(session: AsyncSession, event_id: UUID) -> Event | None:
    row = (await session.execute(select(event).where(event.c.id == event_id))).mappings().first()
    return _event(row) if row else None


async def find_event(
    session: AsyncSession,
    competition_id: UUID,
    discipline_key: str,
    category_id: UUID,
    round_: Round,
) -> Event | None:
    """The competition's event for this discipline, category and round, if it has one."""
    row = (
        (
            await session.execute(
                select(event)
                .where(
                    event.c.competition_id == competition_id,
                    event.c.discipline_key == discipline_key,
                    event.c.category_id == category_id,
                    event.c.round == round_.value,
                )
                .order_by(event.c.id)
                .limit(1)
            )
        )
        .mappings()
        .first()
    )
    return _event(row) if row else None


# ---------------------------------------------------------------- sources and results


async def source_document_for_url(session: AsyncSession, url: str) -> UUID:
    """The document row for this page, created on first use."""
    await session.execute(
        insert(source_document)
        .values(id=new_id(), kind="url", url=url)
        .on_conflict_do_nothing(index_elements=["url"], index_where=text("kind = 'url'"))
    )
    found: UUID = (
        await session.execute(
            select(source_document.c.id).where(
                source_document.c.kind == "url", source_document.c.url == url
            )
        )
    ).scalar_one()
    return found


async def snapshot_document(session: AsyncSession, snapshot: SourceSnapshot) -> UUID:
    """The document row for this stored copy, created on first use."""
    await session.execute(
        insert(source_document)
        .values(
            id=new_id(),
            kind="snapshot",
            url=snapshot.url,
            r2_key=snapshot.storage_key,
            content_hash=snapshot.content_hash,
            fetched_at=snapshot.fetched_at,
        )
        .on_conflict_do_nothing(index_elements=["r2_key"], index_where=text("kind = 'snapshot'"))
    )
    found: UUID = (
        await session.execute(
            select(source_document.c.id).where(
                source_document.c.kind == "snapshot",
                source_document.c.r2_key == snapshot.storage_key,
            )
        )
    ).scalar_one()
    return found


def _performance_json(value: Performance | None) -> dict[str, Any] | None:
    if value is None:
        return None
    return {"value": value.value, "unit": value.unit, "direction": value.direction.value}


def _performance(stored: dict[str, Any] | None) -> Performance | None:
    if stored is None:
        return None
    return Performance(stored["value"], stored["unit"], Direction(stored["direction"]))


async def insert_result(session: AsyncSession, item: Result) -> None:
    await session.execute(
        result.insert().values(
            id=item.id,
            event_id=item.event_id,
            athlete_id=item.athlete_id,
            rank=item.rank,
            payload=item.payload,
            schema_version=item.schema_version,
            performance=_performance_json(item.performance),
            status=item.status.value,
            supersedes_id=item.supersedes_id,
            source_document_id=item.source_document_id,
            published_by=item.published_by,
            published_at=item.published_at,
        )
    )


async def ranking_inputs(
    session: AsyncSession, sport_key: str, discipline_key: str, category_key: str
) -> list[RankingInput]:
    """Every published result with a performance in this discipline and category, all seasons,
    oldest first: what rankings and records are computed from."""
    rows = await session.execute(
        select(
            result.c.id,
            result.c.athlete_id,
            result.c.performance,
            result.c.payload,
            result.c.schema_version,
            event.c.event_date,
            competition.c.level,
        )
        .join(event, result.c.event_id == event.c.id)
        .join(competition, event.c.competition_id == competition.c.id)
        .join(category, event.c.category_id == category.c.id)
        .where(
            event.c.sport_key == sport_key,
            event.c.discipline_key == discipline_key,
            category.c.key == category_key,
            result.c.status == "published",
            func.jsonb_typeof(result.c.performance) == "object",
        )
        .order_by(event.c.event_date, result.c.id)
    )
    inputs = []
    for row in rows.mappings():
        performance = _performance(row["performance"])
        if performance is None:  # excluded by the query; keeps the type checker sure
            continue
        inputs.append(
            RankingInput(
                athlete_id=row["athlete_id"],
                result_id=row["id"],
                performance=performance,
                achieved_on=row["event_date"],
                competition_level=CompetitionLevel(row["level"]),
                payload=row["payload"],
                schema_version=row["schema_version"],
            )
        )
    return inputs


async def set_result_status(
    session: AsyncSession,
    result_id: UUID,
    status: ResultStatus,
    *,
    retraction_reason: str | None = None,
) -> None:
    """Move a result on (published → superseded or retracted); the trigger allows nothing else."""
    await session.execute(
        update(result)
        .where(result.c.id == result_id)
        .values(status=status.value, retraction_reason=retraction_reason, updated_at=func.now())
    )


async def get_result(
    session: AsyncSession, result_id: UUID, *, for_update: bool = False
) -> Result | None:
    query = select(result).where(result.c.id == result_id)
    rows = await session.execute(query.with_for_update() if for_update else query)
    row = rows.mappings().first()
    return _result(row) if row is not None else None


def _result(row: RowMapping) -> Result:
    return Result(
        id=row["id"],
        event_id=row["event_id"],
        athlete_id=row["athlete_id"],
        rank=row["rank"],
        payload=row["payload"],
        schema_version=row["schema_version"],
        performance=_performance(row["performance"]),
        status=ResultStatus(row["status"]),
        supersedes_id=row["supersedes_id"],
        source_document_id=row["source_document_id"],
        published_by=row["published_by"],
        published_at=row["published_at"],
        retraction_reason=row["retraction_reason"],
    )


# ---------------------------------------------------------------- public reads


async def list_competitions(
    session: AsyncSession,
    *,
    sport_key: str | None,
    level: str | None,
    country: str | None,
    limit: int,
    after: UUID | None,
) -> list[Competition]:
    """Newest first (UUIDv7 order, descending), ``limit`` after the ``after`` cursor."""
    query = select(competition).order_by(competition.c.id.desc()).limit(limit)
    if after is not None:
        query = query.where(competition.c.id < after)
    if sport_key is not None:
        query = query.where(competition.c.sport_key == sport_key)
    if level is not None:
        query = query.where(competition.c.level == level)
    if country is not None:
        query = query.where(competition.c.country == country)
    rows = await session.execute(query)
    return [_competition(row) for row in rows.mappings()]


async def published_results_of_event(session: AsyncSession, event_id: UUID) -> list[Result]:
    """Placings first (rank order), then results without a rank (DNF, DQ)."""
    rows = await session.execute(
        select(result)
        .where(result.c.event_id == event_id, result.c.status == ResultStatus.PUBLISHED.value)
        .order_by(result.c.rank.asc().nulls_last(), result.c.id)
    )
    return [_result(row) for row in rows.mappings()]


async def published_results_of_athlete(
    session: AsyncSession, athlete_id: UUID
) -> list[tuple[Result, Event, Competition]]:
    """Newest first, each with its event and competition."""
    rows = await session.execute(
        select(
            result,
            *(c.label(f"e__{c.name}") for c in event.c),
            *(c.label(f"c__{c.name}") for c in competition.c),
        )
        .join(event, event.c.id == result.c.event_id)
        .join(competition, competition.c.id == event.c.competition_id)
        .where(result.c.athlete_id == athlete_id, result.c.status == ResultStatus.PUBLISHED.value)
        .order_by(event.c.event_date.desc(), result.c.id.desc())
    )
    found = []
    for row in rows.mappings():
        event_row = {c.name: row[f"e__{c.name}"] for c in event.c}
        competition_row = {c.name: row[f"c__{c.name}"] for c in competition.c}
        found.append((_result(row), _event(event_row), _competition(competition_row)))
    return found


async def superseded_by(session: AsyncSession, result_id: UUID) -> UUID | None:
    """The correction that replaced this result, if any."""
    found: UUID | None = await session.scalar(
        select(result.c.id).where(result.c.supersedes_id == result_id)
    )
    return found


async def source_url_of(session: AsyncSession, document_id: UUID) -> str | None:
    found: str | None = await session.scalar(
        select(source_document.c.url).where(source_document.c.id == document_id)
    )
    return found
