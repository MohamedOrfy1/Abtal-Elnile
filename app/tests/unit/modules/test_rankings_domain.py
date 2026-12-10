"""The rankings rules without a database: seasons, record histories and reading event keys."""

import random
from datetime import date
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from abtal.modules.rankings.domain import (
    RecordKey,
    ranking_keys_of,
    record_history,
    record_keys_of,
    season_results,
)
from abtal.sports.contracts import Direction, Performance, RankingInput, RankingKey
from abtal.sports.registry import load_registry

pytestmark = pytest.mark.unit

PLUGINS = load_registry()
SWIMMING = PLUGINS.sport("swimming")
SQUASH = PLUGINS.sport("squash")


def swim(n: int, time_ms: int, on: date, athlete: int = 1) -> RankingInput:
    return RankingInput(
        athlete_id=UUID(int=athlete),
        result_id=UUID(int=1000 + n),
        performance=Performance(time_ms, "ms", Direction.LOWER_IS_BETTER),
        achieved_on=on,
    )


def test_a_season_holds_only_its_own_results() -> None:
    results = [swim(1, 55_000, date(2025, 12, 31)), swim(2, 54_000, date(2026, 1, 1))]

    assert season_results(SWIMMING, results, "2026") == [results[1]]


def test_a_record_must_be_beaten_not_equalled() -> None:
    results = [
        swim(1, 55_000, date(2026, 1, 10)),
        swim(2, 54_500, date(2026, 3, 1), athlete=2),
        swim(3, 54_500, date(2026, 5, 1), athlete=3),  # equals it: no record
        swim(4, 54_800, date(2026, 6, 1)),
        swim(5, 54_100, date(2026, 8, 1), athlete=3),
    ]

    history = record_history(SWIMMING, reversed(results))  # input order doesn't matter

    assert [entry.result_id.int - 1000 for entry in history] == [1, 2, 5]


def test_squash_keeps_no_records() -> None:
    assert record_history(SQUASH, [swim(1, 1, date(2026, 1, 1))]) == []


@given(
    st.lists(
        st.tuples(st.integers(40_000, 60_000), st.dates(date(2020, 1, 1), date(2026, 12, 31))),
        min_size=1,
        max_size=30,
    ),
    st.randoms(),
)
def test_a_record_history_only_gets_faster_and_ends_with_the_best(
    swims: list[tuple[int, date]], shuffler: random.Random
) -> None:
    results = [swim(n, time_ms, on) for n, (time_ms, on) in enumerate(swims)]
    shuffled = results[:]
    shuffler.shuffle(shuffled)

    history = record_history(SWIMMING, shuffled)

    times = [entry.performance.value for entry in history]
    assert times == sorted(times, reverse=True)
    assert len(set(times)) == len(times)  # strictly faster each time
    assert times[-1] == min(time_ms for time_ms, _ in swims)
    assert history == record_history(SWIMMING, results)


def test_ranking_keys_are_read_from_the_event_once_each() -> None:
    key = {"sport": "swimming", "discipline": "100_free_lcm", "category": "senior_women"}
    payload = {"ranking_keys": [key | {"season": "2026"}, key | {"season": "2026"}]}

    assert ranking_keys_of(payload) == [
        RankingKey("swimming", "100_free_lcm", "senior_women", "2026")
    ]
    assert ranking_keys_of({"ranking_keys": []}) == ranking_keys_of({}) == []


def test_records_are_all_time_so_seasons_collapse() -> None:
    keys = [
        RankingKey("swimming", "100_free_lcm", "senior_women", "2025"),
        RankingKey("swimming", "100_free_lcm", "senior_women", "2026"),
    ]

    assert record_keys_of(keys) == [RecordKey("swimming", "100_free_lcm", "senior_women")]
