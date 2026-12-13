"""The rankings module's public interface: rebuild and read national rankings and records.

The workers call the rebuilds when a ``result.*`` event names a ranking (FR-10: within 60 s of
publishing); the public API will call the reads. Results come from the competitions module's
service, the rules from the sport plug-in.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from abtal.modules.competitions import service as competitions
from abtal.modules.rankings import repository as repo
from abtal.modules.rankings.domain import (
    RankingRow,
    RecordKey,
    RecordRow,
    ranking_keys_of,
    record_history,
    record_keys_of,
    season_results,
)
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.contracts import RankedEntry, RankingInput, RankingKey
from abtal.sports.registry import PluginRegistry

__all__ = [
    "AthleteRanking",
    "RankingKey",
    "RankingRow",
    "RecordKey",
    "RecordRow",
    "athlete_rankings",
    "athlete_records",
    "ranking",
    "ranking_keys_of",
    "rebuild_ranking",
    "rebuild_records",
    "record_keys_of",
    "records",
    "sport_records",
]


async def rebuild_ranking(
    uow: UnitOfWork, plugins: PluginRegistry, key: RankingKey
) -> list[RankedEntry]:
    """Recompute one ranking from every published result in its season, with the sport's rule."""
    sport = plugins.sport(key.sport)
    await repo.lock(
        uow.session, f"ranking:{key.sport}:{key.discipline}:{key.category}:{key.season}"
    )
    category_id = await competitions.category_id_of(uow, key.sport, key.category)
    results = await competitions.ranking_inputs(uow, key.sport, key.discipline, key.category)
    entries = sport.rank(season_results(sport, results, key.season), key)
    await repo.replace_ranking(uow.session, key, category_id, entries, datetime.now(UTC))
    return entries


async def rebuild_records(
    uow: UnitOfWork, plugins: PluginRegistry, key: RecordKey
) -> list[RankingInput]:
    """Recompute one record's history from every published result, all seasons (records are
    all-time). A sport without records (squash) gets an empty history."""
    sport = plugins.sport(key.sport)
    await repo.lock(uow.session, f"records:{key.sport}:{key.discipline}:{key.category}")
    category_id = await competitions.category_id_of(uow, key.sport, key.category)
    results = await competitions.ranking_inputs(uow, key.sport, key.discipline, key.category)
    history = record_history(sport, results)
    await repo.replace_records(uow.session, key, category_id, history)
    return history


async def ranking(uow: UnitOfWork, key: RankingKey) -> list[RankingRow]:
    category_id = await competitions.category_id_of(uow, key.sport, key.category)
    return await repo.ranking(uow.session, key, category_id)


async def records(uow: UnitOfWork, key: RecordKey) -> list[RecordRow]:
    """The record's history, newest first; the first row is the current record."""
    category_id = await competitions.category_id_of(uow, key.sport, key.category)
    return await repo.records(uow.session, key, category_id)


async def sport_records(
    uow: UnitOfWork, sport_key: str, *, include_history: bool = False
) -> list[tuple[RecordKey, RecordRow]]:
    """Every national record of a sport, keyed by discipline, category and condition."""
    found = await repo.sport_records(uow.session, sport_key, include_history=include_history)
    category_keys: dict[UUID, str] = {}
    out = []
    for discipline, category_id, condition, row in found:
        if category_id not in category_keys:
            category_keys[category_id] = await competitions.category_key_of(uow, category_id)
        out.append((RecordKey(sport_key, discipline, category_keys[category_id], condition), row))
    return out


@dataclass(frozen=True)
class AthleteRanking:
    key: RankingKey
    rank: int


async def athlete_rankings(uow: UnitOfWork, athlete_id: UUID) -> list[AthleteRanking]:
    """Every ranking the athlete appears in, newest season first."""
    keys: dict[UUID, str] = {}
    out = []
    for sport, discipline, category_id, season, rank in await repo.athlete_rankings(
        uow.session, athlete_id
    ):
        if category_id not in keys:
            keys[category_id] = await competitions.category_key_of(uow, category_id)
        out.append(AthleteRanking(RankingKey(sport, discipline, keys[category_id], season), rank))
    return out


async def athlete_records(uow: UnitOfWork, athlete_id: UUID) -> list[tuple[RecordKey, RecordRow]]:
    """The national records the athlete holds now."""
    keys: dict[UUID, str] = {}
    out = []
    for sport, discipline, category_id, condition, row in await repo.athlete_records(
        uow.session, athlete_id
    ):
        if category_id not in keys:
            keys[category_id] = await competitions.category_key_of(uow, category_id)
        out.append((RecordKey(sport, discipline, keys[category_id], condition), row))
    return out
