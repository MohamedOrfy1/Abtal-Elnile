"""Rankings storage: the ``ranking_entry`` and ``national_record`` read models.

Each rebuild replaces one ranking (or one record history) inside a transaction that first takes a
Postgres advisory lock on its key, so two workers rebuilding the same ranking at once queue up
instead of interleaving. A partial unique index keeps one current record per key.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    PrimaryKeyConstraint,
    Table,
    Text,
    Uuid,
    delete,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.modules.rankings.domain import RankingRow, RecordKey, RecordRow
from abtal.platform.db import metadata, timestamps
from abtal.platform.ids import new_id
from abtal.sports.contracts import (
    Direction,
    Performance,
    RankedEntry,
    RankingInput,
    RankingKey,
)

ranking_entry = Table(
    "ranking_entry",
    metadata,
    Column("sport_key", Text, nullable=False),
    Column("discipline_key", Text, nullable=False),
    Column("category_id", Uuid, ForeignKey("category.id"), nullable=False),
    Column("season", Text, nullable=False),
    Column("rank", Integer, nullable=False),
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), nullable=False),
    Column("best_result_id", Uuid, ForeignKey("result.id"), nullable=False),
    Column("performance", JSONB, nullable=False),
    Column("computed_at", DateTime(timezone=True), nullable=False),
    *timestamps(),
    PrimaryKeyConstraint("sport_key", "discipline_key", "category_id", "season", "athlete_id"),
    CheckConstraint("rank >= 1", name="rank"),
    Index("ix_ranking_entry_order", "sport_key", "discipline_key", "category_id", "season", "rank"),
)

national_record = Table(
    "national_record",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("sport_key", Text, nullable=False),
    Column("discipline_key", Text, nullable=False),
    Column("category_id", Uuid, ForeignKey("category.id"), nullable=False),
    Column("condition", Text, nullable=False, server_default=""),
    Column("result_id", Uuid, ForeignKey("result.id"), nullable=False),
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), nullable=False),
    Column("performance", JSONB, nullable=False),
    Column("set_on", Date, nullable=False),
    Column("is_current", Boolean, nullable=False),
    *timestamps(),
    # One current record per sport, discipline, category and condition (CLAUDE.md, domain model).
    Index(
        "uq_national_record_current",
        "sport_key",
        "discipline_key",
        "category_id",
        "condition",
        unique=True,
        postgresql_where=text("is_current"),
    ),
)


async def lock(session: AsyncSession, name: str) -> None:
    """Hold an advisory lock on ``name`` until the transaction ends."""
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(name, 0))))


def _performance_json(value: Performance) -> dict[str, Any]:
    return {"value": value.value, "unit": value.unit, "direction": value.direction.value}


def _performance(stored: dict[str, Any]) -> Performance:
    return Performance(stored["value"], stored["unit"], Direction(stored["direction"]))


def _ranking_where(key: RankingKey, category_id: UUID) -> list[Any]:
    return [
        ranking_entry.c.sport_key == key.sport,
        ranking_entry.c.discipline_key == key.discipline,
        ranking_entry.c.category_id == category_id,
        ranking_entry.c.season == key.season,
    ]


async def replace_ranking(
    session: AsyncSession,
    key: RankingKey,
    category_id: UUID,
    entries: Sequence[RankedEntry],
    computed_at: datetime,
) -> None:
    await session.execute(delete(ranking_entry).where(*_ranking_where(key, category_id)))
    if entries:
        await session.execute(
            ranking_entry.insert(),
            [
                {
                    "sport_key": key.sport,
                    "discipline_key": key.discipline,
                    "category_id": category_id,
                    "season": key.season,
                    "rank": entry.rank,
                    "athlete_id": entry.athlete_id,
                    "best_result_id": entry.best_result_id,
                    "performance": _performance_json(entry.performance),
                    "computed_at": computed_at,
                }
                for entry in entries
            ],
        )


async def ranking(session: AsyncSession, key: RankingKey, category_id: UUID) -> list[RankingRow]:
    rows = await session.execute(
        select(ranking_entry)
        .where(*_ranking_where(key, category_id))
        .order_by(ranking_entry.c.rank, ranking_entry.c.athlete_id)
    )
    return [
        RankingRow(
            rank=row["rank"],
            athlete_id=row["athlete_id"],
            best_result_id=row["best_result_id"],
            performance=_performance(row["performance"]),
            computed_at=row["computed_at"],
        )
        for row in rows.mappings()
    ]


def _record_where(key: RecordKey, category_id: UUID) -> list[Any]:
    return [
        national_record.c.sport_key == key.sport,
        national_record.c.discipline_key == key.discipline,
        national_record.c.category_id == category_id,
        national_record.c.condition == key.condition,
    ]


async def replace_records(
    session: AsyncSession, key: RecordKey, category_id: UUID, history: Sequence[RankingInput]
) -> None:
    """Replace the record history for ``key``; the last entry of ``history`` is current."""
    await session.execute(delete(national_record).where(*_record_where(key, category_id)))
    if history:
        await session.execute(
            national_record.insert(),
            [
                {
                    "id": new_id(),
                    "sport_key": key.sport,
                    "discipline_key": key.discipline,
                    "category_id": category_id,
                    "condition": key.condition,
                    "result_id": entry.result_id,
                    "athlete_id": entry.athlete_id,
                    "performance": _performance_json(entry.performance),
                    "set_on": entry.achieved_on,
                    "is_current": position == len(history) - 1,
                }
                for position, entry in enumerate(history)
            ],
        )


async def records(session: AsyncSession, key: RecordKey, category_id: UUID) -> list[RecordRow]:
    """The record history for ``key``, newest first."""
    rows = await session.execute(
        select(national_record)
        .where(*_record_where(key, category_id))
        .order_by(national_record.c.set_on.desc(), national_record.c.is_current.desc())
    )
    return [
        RecordRow(
            result_id=row["result_id"],
            athlete_id=row["athlete_id"],
            performance=_performance(row["performance"]),
            set_on=row["set_on"],
            is_current=row["is_current"],
        )
        for row in rows.mappings()
    ]


async def sport_records(
    session: AsyncSession, sport_key: str, *, include_history: bool
) -> list[tuple[str, UUID, str, RecordRow]]:
    """Every record of a sport as (discipline, category ID, condition, row): the current ones,
    and with ``include_history`` the previous holders too, newest first within each record."""
    query = select(national_record).where(national_record.c.sport_key == sport_key)
    if not include_history:
        query = query.where(national_record.c.is_current)
    rows = await session.execute(
        query.order_by(
            national_record.c.discipline_key,
            national_record.c.category_id,
            national_record.c.condition,
            national_record.c.set_on.desc(),
            national_record.c.is_current.desc(),
        )
    )
    return [
        (
            row["discipline_key"],
            row["category_id"],
            row["condition"],
            RecordRow(
                result_id=row["result_id"],
                athlete_id=row["athlete_id"],
                performance=_performance(row["performance"]),
                set_on=row["set_on"],
                is_current=row["is_current"],
            ),
        )
        for row in rows.mappings()
    ]


async def athlete_rankings(
    session: AsyncSession, athlete_id: UUID
) -> list[tuple[str, str, UUID, str, int]]:
    """Every ranking the athlete is in, as (sport, discipline, category ID, season, rank)."""
    rows = await session.execute(
        select(
            ranking_entry.c.sport_key,
            ranking_entry.c.discipline_key,
            ranking_entry.c.category_id,
            ranking_entry.c.season,
            ranking_entry.c.rank,
        )
        .where(ranking_entry.c.athlete_id == athlete_id)
        .order_by(ranking_entry.c.season.desc(), ranking_entry.c.rank)
    )
    return [(r[0], r[1], r[2], r[3], r[4]) for r in rows.all()]


async def athlete_records(
    session: AsyncSession, athlete_id: UUID
) -> list[tuple[str, str, UUID, str, RecordRow]]:
    """The national records the athlete holds now."""
    rows = await session.execute(
        select(national_record)
        .where(national_record.c.athlete_id == athlete_id, national_record.c.is_current)
        .order_by(national_record.c.sport_key, national_record.c.discipline_key)
    )
    return [
        (
            row["sport_key"],
            row["discipline_key"],
            row["category_id"],
            row["condition"],
            RecordRow(
                result_id=row["result_id"],
                athlete_id=row["athlete_id"],
                performance=_performance(row["performance"]),
                set_on=row["set_on"],
                is_current=row["is_current"],
            ),
        )
        for row in rows.mappings()
    ]
