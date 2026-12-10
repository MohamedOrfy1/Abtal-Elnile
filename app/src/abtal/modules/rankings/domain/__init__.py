"""The rankings domain: national rankings and national records, rebuilt from published results.

Both are read models (domain model): never edited by hand, always recomputable from Postgres.
An event names the rankings a result can change; each is rebuilt from scratch, so a rebuild is
idempotent, a redelivered event is harmless, and corrections and retractions can take the same
path. The sport plug-in decides how results combine (``rank``) and what beats a record
(``is_record``). Plain data and rules only.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from abtal.sports.contracts import Performance, RankingInput, RankingKey, SportPlugin


@dataclass(frozen=True)
class RecordKey:
    """One national record: a sport, discipline and category (domain model). ``condition`` would
    split a record further (a pool length, say); no sport needs it in v1, as swimming's
    disciplines already name the course."""

    sport: str
    discipline: str
    category: str
    condition: str = ""


@dataclass(frozen=True)
class RankingRow:
    rank: int
    athlete_id: UUID
    best_result_id: UUID
    performance: Performance
    computed_at: datetime


@dataclass(frozen=True)
class RecordRow:
    result_id: UUID
    athlete_id: UUID
    performance: Performance
    set_on: date
    is_current: bool


def season_results(
    sport: SportPlugin, results: Iterable[RankingInput], season: str
) -> list[RankingInput]:
    """The results that count for ``season``, by the sport's own season rule."""
    return [entry for entry in results if sport.season_of(entry.achieved_on) == season]


def record_history(sport: SportPlugin, results: Iterable[RankingInput]) -> list[RankingInput]:
    """Every result that set a record when it happened, oldest first; the last is the current
    record. Results are replayed in date order (then publication order, for one day), and each
    one the sport counts as beating the record so far becomes the next record."""
    history: list[RankingInput] = []
    for entry in sorted(results, key=lambda e: (e.achieved_on, str(e.result_id))):
        if sport.is_record(entry, history[-1] if history else None):
            history.append(entry)
    return history


def ranking_keys_of(payload: Mapping[str, Any]) -> list[RankingKey]:
    """The rankings a ``result.*`` event says it can change; none when it has none."""
    keys: Sequence[Mapping[str, str]] = payload.get("ranking_keys") or []
    return list(
        dict.fromkeys(
            RankingKey(k["sport"], k["discipline"], k["category"], k["season"]) for k in keys
        )
    )


def record_keys_of(keys: Iterable[RankingKey]) -> list[RecordKey]:
    """Records are all-time, so seasons collapse: one record key per discipline and category."""
    return list(dict.fromkeys(RecordKey(k.sport, k.discipline, k.category) for k in keys))
