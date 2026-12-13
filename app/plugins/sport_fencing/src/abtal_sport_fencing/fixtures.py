"""Contract fixtures for fencing (see abtal.sports.testkit): every case here is checked in CI."""

from datetime import date

from abtal.sports.contracts import CompetitionLevel, Direction, Performance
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


def _placing(value: int) -> Performance:
    return Performance(value, "placement", Direction.LOWER_IS_BETTER)


def _bout(fmt: str, a: int, b: int, outcome: str = "completed") -> dict[str, object]:
    return {"format": fmt, "touches": {"side_1": a, "side_2": b}, "outcome": outcome}


WORLD, NATIONAL, LOCAL = CompetitionLevel.WORLD, CompetitionLevel.NATIONAL, CompetitionLevel.LOCAL

FIXTURES = SportFixtures(
    sport="fencing",
    valid=(
        PayloadCase(
            "champion",
            {
                "placement": 1,
                "field_size": 207,
                "round_reached": "W",
                "pool": {"victories": 6, "defeats": 0},
            },
            1,
            _placing(1),
        ),
        PayloadCase("finalist", {"placement": 2, "round_reached": "F"}, 1, _placing(2)),
        PayloadCase(
            "semi_finalist",
            {"placement": 3, "field_size": 64, "round_reached": "SF"},
            1,
            _placing(3),
        ),
        PayloadCase("last_eight", {"placement": 7, "round_reached": "T8"}, 1, _placing(7)),
        PayloadCase(
            "last_32", {"placement": 18, "field_size": 207, "round_reached": "T32"}, 1, _placing(18)
        ),
        PayloadCase(
            "out_in_the_pools",
            {"placement": 150, "field_size": 207, "round_reached": "pool"},
            1,
            _placing(150),
        ),
    ),
    invalid=(
        InvalidPayloadCase("no_placement", {"field_size": 30}, 1, frozenset({""})),
        InvalidPayloadCase("placement_zero", {"placement": 0}, 1, frozenset({"/placement"})),
        InvalidPayloadCase(
            "unknown_round",
            {"placement": 1, "round_reached": "QF"},
            1,
            frozenset({"/round_reached"}),
        ),
        InvalidPayloadCase(
            "outside_the_field", {"placement": 40, "field_size": 32}, 1, frozenset({"/placement"})
        ),
        InvalidPayloadCase(
            "placing_doesnt_fit_the_round",
            {"placement": 4, "round_reached": "SF"},
            1,
            frozenset({"/placement"}),
        ),
        InvalidPayloadCase(
            "top_eight_but_out_in_the_pools",
            {"placement": 6, "round_reached": "pool"},
            1,
            frozenset({"/round_reached"}),
        ),
        InvalidPayloadCase("unknown_field", {"placement": 1, "medal": "gold"}, 1, frozenset({""})),
        InvalidPayloadCase(
            "unknown_discipline", {"placement": 1}, 1, frozenset({""}), discipline="sabre_team"
        ),
    ),
    best_first=(
        "champion",
        "finalist",
        "semi_finalist",
        "last_eight",
        "last_32",
        "out_in_the_pools",
    ),
    seasons=(SeasonCase(date(2026, 1, 3), "2026"), SeasonCase(date(2025, 12, 20), "2025")),
    records=(RecordCase(candidate="champion", current=None, is_record=False),),
    rankings=(
        RankingCase(
            "points by placing and level, best four results count",
            results=(
                RankedResult("hesham", "champion", WORLD),  # 100 x 8 = 800
                RankedResult("amer", "semi_finalist", WORLD),  # 50 x 8 = 400
                RankedResult("amer", "champion", NATIONAL),  # 100 x 2 = 200 -> 600
                *(
                    RankedResult("sisi", "champion", LOCAL, on=date(2026, m, 1))
                    for m in range(1, 6)
                ),
            ),  # sisi: 5 x 100, best 4 = 400
            expected=((1, "hesham"), (2, "amer"), (3, "sisi")),
        ),
        RankingCase(
            "equal totals share a rank",
            results=(
                RankedResult("nada", "last_eight"),  # 35 x 2 = 70
                RankedResult("yara", "last_eight"),  # 70
                RankedResult("malak", "last_32"),  # 20
            ),
            expected=((1, "nada"), (1, "yara"), (3, "malak")),
        ),
    ),
    valid_matches=(
        MatchCase("elimination_to_15", _bout("elimination", 15, 12), 1),
        MatchCase("elimination_won_at_time", _bout("elimination", 9, 8), 1),
        MatchCase("pool_bout", _bout("pool", 3, 5), 1),
        MatchCase("withdrawn_mid_bout", _bout("elimination", 7, 7, "withdrawn"), 1),
        MatchCase("walkover", _bout("elimination", 0, 0, "walkover"), 1),
    ),
    invalid_matches=(
        MatchCase("pool_bout_past_five", _bout("pool", 6, 2), 1),
        MatchCase("a_draw", _bout("elimination", 14, 14), 1),
        MatchCase("walkover_with_touches", _bout("elimination", 5, 0, "walkover"), 1),
        MatchCase("past_fifteen", _bout("elimination", 16, 14), 1),
    ),
)
