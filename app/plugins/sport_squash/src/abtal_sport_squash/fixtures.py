"""Contract fixtures for squash (see abtal.sports.testkit): every case here is checked in CI."""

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


def _placement(value: int) -> Performance:
    return Performance(value, "placement", Direction.LOWER_IS_BETTER)


def _games(*scores: tuple[int, int]) -> list[dict[str, int]]:
    return [{"side_1": a, "side_2": b} for a, b in scores]


WORLD, NATIONAL, LOCAL = CompetitionLevel.WORLD, CompetitionLevel.NATIONAL, CompetitionLevel.LOCAL

FIXTURES = SportFixtures(
    sport="squash",
    valid=(
        PayloadCase("winner", {"placement_round": "W", "matches_won": 5}, 1, _placement(1)),
        PayloadCase("finalist", {"placement_round": "F", "matches_won": 4}, 1, _placement(2)),
        PayloadCase("semi_finalist", {"placement_round": "SF", "matches_won": 3}, 1, _placement(3)),
        PayloadCase("quarter_finalist", {"placement_round": "QF"}, 1, _placement(4)),
        PayloadCase("last_16", {"placement_round": "R16", "matches_won": 1}, 1, _placement(5)),
        PayloadCase("first_round", {"placement_round": "R64", "matches_won": 0}, 1, _placement(7)),
        # Schema v2: the same, plus the draw's PSA tier.
        PayloadCase(
            "platinum_winner", {"placement_round": "W", "tier": "platinum"}, 2, _placement(1)
        ),
        PayloadCase(
            "challenger_finalist",
            {"placement_round": "F", "tier": "challenger_3"},
            2,
            _placement(2),
        ),
        PayloadCase("untiered_semi_finalist", {"placement_round": "SF"}, 2, _placement(3)),
    ),
    invalid=(
        InvalidPayloadCase(
            "unknown_round", {"placement_round": "R128"}, 1, frozenset({"/placement_round"})
        ),
        InvalidPayloadCase("missing_round", {"matches_won": 2}, 1, frozenset({""})),
        InvalidPayloadCase(
            "too_many_wins_for_a_quarter_final",
            {"placement_round": "QF", "matches_won": 5},
            1,
            frozenset({"/matches_won"}),
        ),
        InvalidPayloadCase(
            "winner_without_a_win",
            {"placement_round": "W", "matches_won": 0},
            1,
            frozenset({"/matches_won"}),
        ),
        InvalidPayloadCase(
            "unknown_field", {"placement_round": "W", "seed": 1}, 1, frozenset({""})
        ),
        InvalidPayloadCase(
            "tier_in_schema_v1", {"placement_round": "W", "tier": "gold"}, 1, frozenset({""})
        ),
        InvalidPayloadCase(
            "unknown_tier", {"placement_round": "W", "tier": "diamond"}, 2, frozenset({"/tier"})
        ),
        InvalidPayloadCase(
            "challenger_without_prize",
            {"placement_round": "W", "tier": "challenger_"},
            2,
            frozenset({"/tier"}),
        ),
        InvalidPayloadCase(
            "unknown_discipline", {"placement_round": "W"}, 1, frozenset({""}), discipline="doubles"
        ),
    ),
    best_first=(
        "winner",
        "finalist",
        "semi_finalist",
        "quarter_finalist",
        "last_16",
        "first_round",
    ),
    seasons=(SeasonCase(date(2026, 1, 3), "2026"), SeasonCase(date(2025, 12, 20), "2025")),
    records=(RecordCase(candidate="winner", current=None, is_record=False),),
    rankings=(
        RankingCase(
            "points by placement and level, best four results count",
            results=(
                RankedResult("nour", "winner", NATIONAL),  # 100 x 2 = 200
                RankedResult("nour", "semi_finalist", WORLD),  # 50 x 8 = 400 -> 600
                RankedResult("hania", "finalist", WORLD),  # 70 x 8 = 560
                *(
                    RankedResult("salma", "winner", LOCAL, on=date(2026, m, 1)) for m in range(1, 6)
                ),  # 5 x 100, best 4 = 400
            ),
            expected=((1, "nour"), (2, "hania"), (3, "salma")),
        ),
        RankingCase(
            "equal totals share a rank",
            results=(
                RankedResult("amina", "quarter_finalist"),  # 70
                RankedResult("farida", "quarter_finalist"),  # 70
                RankedResult("jana", "last_16"),  # 40
            ),
            expected=((1, "amina"), (1, "farida"), (3, "jana")),
        ),
        RankingCase(
            "a PSA tier outweighs the flat world level",
            results=(
                RankedResult("nour", "platinum_winner", WORLD),  # 100 x 8 = 800
                RankedResult("hania", "semi_finalist", WORLD),  # no tier: 50 x 8 = 400
                RankedResult("salma", "challenger_finalist", WORLD),  # 70 x 1 = 70
            ),
            expected=((1, "nour"), (2, "hania"), (3, "salma")),
        ),
    ),
    valid_matches=(
        MatchCase(
            "straight_games",
            {
                "games": _games((11, 5), (11, 7), (11, 9)),
                "duration_min": 32,
                "outcome": "completed",
            },
            1,
        ),
        MatchCase(
            "five_games_with_a_tie_break",
            {"games": _games((11, 8), (9, 11), (12, 10), (7, 11), (11, 6)), "outcome": "completed"},
            1,
        ),
        MatchCase("retired_mid_game", {"games": _games((11, 7), (5, 3)), "outcome": "retired"}, 1),
        MatchCase("walkover", {"games": [], "outcome": "walkover"}, 1),
    ),
    invalid_matches=(
        MatchCase(
            "no_two_point_lead",
            {"games": _games((11, 10), (11, 5), (11, 3)), "outcome": "completed"},
            1,
        ),
        MatchCase(
            "game_after_the_match_was_won",
            {"games": _games((11, 1), (11, 2), (11, 3), (11, 4)), "outcome": "completed"},
            1,
        ),
        MatchCase(
            "completed_without_a_winner",
            {"games": _games((11, 1), (11, 2)), "outcome": "completed"},
            1,
        ),
        MatchCase("walkover_with_games", {"games": _games((11, 0)), "outcome": "walkover"}, 1),
        MatchCase(
            "impossible_unfinished_score",
            {"games": _games((11, 7), (14, 10)), "outcome": "retired"},
            1,
        ),
        MatchCase("six_games", {"games": _games(*[(11, 9)] * 6), "outcome": "completed"}, 1),
    ),
)
