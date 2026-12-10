"""Contract fixtures for swimming (see abtal.sports.testkit): every case here is checked in CI."""

from datetime import date

from abtal.sports.contracts import Direction, Performance
from abtal.sports.testkit import (
    InvalidPayloadCase,
    PayloadCase,
    RankedResult,
    RankingCase,
    RecordCase,
    SeasonCase,
    SportFixtures,
)


def _ms(value: int) -> Performance:
    return Performance(value, "ms", Direction.LOWER_IS_BETTER)


FREE_100_LCM = "100_free_lcm"

FIXTURES = SportFixtures(
    sport="swimming",
    valid=(
        PayloadCase(
            "fast",
            {
                "status": "ok",
                "time_ms": 48950,
                "pool_length_m": 50,
                "reaction_ms": 620,
                "splits_ms": [23410, 48950],
            },
            1,
            _ms(48950),
            FREE_100_LCM,
        ),
        PayloadCase(
            "steady",
            {"status": "ok", "time_ms": 50120, "pool_length_m": 50},
            1,
            _ms(50120),
            FREE_100_LCM,
        ),
        PayloadCase(
            "slower",
            {"status": "ok", "time_ms": 52300, "pool_length_m": 50, "splits_ms": [25100]},
            1,
            _ms(52300),
            FREE_100_LCM,
        ),
        PayloadCase(
            "short_course",
            {
                "status": "ok",
                "time_ms": 47800,
                "pool_length_m": 25,
                "splits_ms": [11300, 23400, 35700, 47800],
            },
            1,
            _ms(47800),
            "100_free_scm",
        ),
        PayloadCase(
            "relay",
            {
                "status": "ok",
                "time_ms": 200100,
                "pool_length_m": 50,
                "splits_ms": [49900, 100200, 150300, 200100],
            },
            1,
            _ms(200100),
            "4x100_free_lcm",
        ),
        PayloadCase(
            "disqualified",
            {"status": "dq", "time_ms": 49000, "pool_length_m": 50},
            1,
            None,
            FREE_100_LCM,
        ),
        PayloadCase("did_not_start", {"status": "dns", "pool_length_m": 50}, 1, None, FREE_100_LCM),
    ),
    invalid=(
        InvalidPayloadCase(
            "wrong_pool_for_the_course",
            {"status": "ok", "time_ms": 50000, "pool_length_m": 25},
            1,
            frozenset({"/pool_length_m"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "odd_pool_length",
            {"status": "ok", "time_ms": 50000, "pool_length_m": 33},
            1,
            frozenset({"/pool_length_m"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "finished_without_a_time",
            {"status": "ok", "pool_length_m": 50},
            1,
            frozenset({"/time_ms"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "splits_going_backwards",
            {"status": "ok", "time_ms": 50000, "pool_length_m": 50, "splits_ms": [26000, 25000]},
            1,
            frozenset({"/splits_ms/1"}),
            "200_free_lcm",
        ),
        InvalidPayloadCase(
            "split_after_the_finish",
            {"status": "ok", "time_ms": 50000, "pool_length_m": 50, "splits_ms": [26000, 51000]},
            1,
            frozenset({"/splits_ms/1"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "too_many_splits",
            {
                "status": "ok",
                "time_ms": 50000,
                "pool_length_m": 50,
                "splits_ms": [12000, 26000, 38000],
            },
            1,
            frozenset({"/splits_ms"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "time_for_a_non_starter",
            {"status": "dns", "time_ms": 50000, "pool_length_m": 50},
            1,
            frozenset({"/time_ms"}),
            FREE_100_LCM,
        ),
        InvalidPayloadCase(
            "unknown_discipline",
            {"status": "ok", "time_ms": 50000, "pool_length_m": 50},
            1,
            frozenset({""}),
            "100_free_olympic",
        ),
    ),
    best_first=("fast", "steady", "slower"),
    seasons=(SeasonCase(date(2026, 7, 30), "2026"), SeasonCase(date(2027, 1, 2), "2027")),
    records=(
        RecordCase(candidate="fast", current="steady", is_record=True),
        RecordCase(candidate="steady", current="fast", is_record=False),
        RecordCase(candidate="steady", current="steady", is_record=False),
        RecordCase(candidate="slower", current=None, is_record=True),
    ),
    rankings=(
        RankingCase(
            "each swimmer's best time counts",
            results=(
                RankedResult("farida", "slower"),
                RankedResult("farida", "fast"),
                RankedResult("hana", "steady"),
            ),
            expected=((1, "farida"), (2, "hana")),
        ),
        RankingCase(
            "equal times share a rank",
            results=(
                RankedResult("lina", "steady"),
                RankedResult("rana", "steady"),
                RankedResult("dina", "slower"),
            ),
            expected=((1, "lina"), (1, "rana"), (3, "dina")),
        ),
    ),
)
