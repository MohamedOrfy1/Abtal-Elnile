"""Contract fixtures for pentathlon (see abtal.sports.testkit): every case here is checked in CI,
in all three formats. The numbers are invented and add up."""

from datetime import date

from abtal.sports.contracts import Direction, Performance
from abtal.sports.testkit import (
    InvalidPayloadCase,
    MatchCase,
    PayloadCase,
    RankedResult,
    RankingCase,
    RecordCase,
    SeasonCase,
    SportFixtures,
)


def _points(value: int) -> Performance:
    return Performance(value, "points", Direction.HIGHER_IS_BETTER)


def _bout(a: int, b: int, outcome: str = "completed") -> dict[str, object]:
    return {"round": "ranking", "touches": {"side_1": a, "side_2": b}, "outcome": outcome}


# 2025 onwards: fencing, obstacle, swimming, laser run.
OBSTACLE_WINNER = {
    "status": "ok",
    "total_points": 1452,
    "fencing": {"points": 260, "victories": 24, "defeats": 11, "bonus_points": 4},
    "obstacle": {"points": 310, "time_ms": 27800},
    "swimming": {"points": 312, "time_ms": 119000},
    "laser_run": {"points": 566, "time_ms": 674000, "handicap_start_ms": 0},
}
OBSTACLE_SECOND = {
    "status": "ok",
    "total_points": 1398,
    "fencing": {"points": 230},
    "obstacle": {"points": 296},
    "swimming": {"points": 302},
    "laser_run": {"points": 580},
    "penalty_points": 10,
}
# 2009 to 2024: fencing, riding, swimming, laser run (Paris 2024 had this format).
LASER_RUN_FORMAT = {
    "status": "ok",
    "total_points": 1392,
    "fencing": {"points": 250, "bonus_points": 2},
    "riding": {"points": 293},
    "swimming": {"points": 307},
    "laser_run": {"points": 540},
}
# Before 2009: shooting and running apart.
CLASSIC_FORMAT = {
    "status": "ok",
    "total_points": 5260,
    "fencing": {"points": 1000},
    "swimming": {"points": 1300},
    "riding": {"points": 1100},
    "shooting": {"points": 1000, "score": 178},
    "running": {"points": 860, "time_ms": 597000},
}

FIXTURES = SportFixtures(
    sport="pentathlon",
    valid=(
        PayloadCase("obstacle_winner", OBSTACLE_WINNER, 3, _points(1452)),
        PayloadCase("obstacle_second", OBSTACLE_SECOND, 3, _points(1398)),
        PayloadCase("laser_run_format", LASER_RUN_FORMAT, 2, _points(1392)),
        PayloadCase("classic_format", CLASSIC_FORMAT, 1, _points(5260)),
        PayloadCase(
            "eliminated_in_the_obstacle",
            {"status": "eliminated", "total_points": 250, "fencing": {"points": 250}},
            3,
            None,
        ),
        PayloadCase("did_not_start", {"status": "dns", "total_points": 0}, 3, None),
    ),
    invalid=(
        InvalidPayloadCase(
            "total_doesnt_add_up",
            {**OBSTACLE_WINNER, "total_points": 1500},
            3,
            frozenset({"/total_points"}),
        ),
        InvalidPayloadCase(
            "finished_without_a_discipline",
            {k: v for k, v in OBSTACLE_WINNER.items() if k != "swimming"},
            3,
            frozenset({"/swimming"}),
        ),
        InvalidPayloadCase(
            "riding_in_the_obstacle_format",
            {**OBSTACLE_WINNER, "riding": {"points": 300}},
            3,
            frozenset({""}),
        ),
        InvalidPayloadCase("obstacle_before_2025", {**OBSTACLE_WINNER}, 2, frozenset({""})),
        InvalidPayloadCase("no_status", {"total_points": 1000}, 3, frozenset({""})),
        InvalidPayloadCase(
            "unknown_status", {"status": "won", "total_points": 1}, 3, frozenset({"/status"})
        ),
        InvalidPayloadCase(
            "negative_points",
            {**OBSTACLE_SECOND, "penalty_points": -10},
            3,
            frozenset({"/penalty_points"}),
        ),
        InvalidPayloadCase(
            "unknown_discipline", OBSTACLE_WINNER, 3, frozenset({""}), discipline="relay"
        ),
    ),
    best_first=("classic_format", "obstacle_winner", "obstacle_second", "laser_run_format"),
    seasons=(SeasonCase(date(2026, 1, 3), "2026"), SeasonCase(date(2025, 12, 20), "2025")),
    records=(
        RecordCase(candidate="obstacle_winner", current=None, is_record=False),
        RecordCase(candidate="obstacle_winner", current="obstacle_second", is_record=False),
    ),
    rankings=(
        RankingCase(
            "each pentathlete's best total in the season",
            results=(
                RankedResult("ahmed", "obstacle_second"),
                RankedResult("ahmed", "obstacle_winner"),  # his best: 1452
                RankedResult("mohamed", "obstacle_second"),  # 1398
                RankedResult("salma", "obstacle_second"),  # 1398: shares 2nd
            ),
            expected=((1, "ahmed"), (2, "mohamed"), (2, "salma")),
        ),
    ),
    valid_matches=(
        MatchCase("one_touch_win", _bout(1, 0), 1),
        MatchCase("double_defeat", _bout(0, 0, "double_defeat"), 1),
        MatchCase("walkover", _bout(0, 0, "walkover"), 1),
    ),
    invalid_matches=(
        MatchCase("completed_without_a_winner", _bout(1, 1), 1),
        MatchCase("walkover_with_a_touch", _bout(1, 0, "walkover"), 1),
        MatchCase("unknown_outcome", _bout(1, 0, "abandoned"), 1),
    ),
)
