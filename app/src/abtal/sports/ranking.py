"""Ranking helpers sport plug-ins can build their ``rank`` and ``season_of`` on."""

from collections.abc import Callable, Iterable
from datetime import date
from typing import Any

from abtal.sports.contracts import RankedEntry, RankingInput

type SortKey = Callable[[RankingInput], Any]


def standard_ranking(
    entries: Iterable[RankingInput], key: SortKey | None = None
) -> list[RankedEntry]:
    """Standard competition ranking ("1224"): best first, equal keys share a rank.

    ``key`` sorts ascending with the best first; by default the performance's own sort key. A sport
    adds tie-breaks by returning a tuple (weightlifting: total, then lower bodyweight). Entries the
    key leaves tied are listed by athlete ID, so the output never depends on the input order.
    """
    sort_key = key or (lambda entry: entry.performance.sort_key())
    ordered = sorted(entries, key=lambda entry: (sort_key(entry), str(entry.athlete_id)))
    ranked: list[RankedEntry] = []
    previous: Any = object()
    for position, entry in enumerate(ordered, start=1):
        current = sort_key(entry)
        rank = ranked[-1].rank if ranked and current == previous else position
        ranked.append(RankedEntry(rank, entry.athlete_id, entry.result_id, entry.performance))
        previous = current
    return ranked


def calendar_year_season(event_date: date) -> str:
    """Seasons are calendar years in v1 for all four sports (domain model: "Decisions")."""
    return str(event_date.year)
