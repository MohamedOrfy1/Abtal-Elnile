"""Squash's own rules: PAR-11 games, best of five, placements and the points table."""

from datetime import date
from uuid import UUID

import pytest

from abtal.sports.contracts import (
    CompetitionLevel,
    Direction,
    Performance,
    RankingInput,
    RankingKey,
)
from abtal_sport_squash import plugin, rules
from abtal_sport_squash.rules import GameState

pytestmark = pytest.mark.unit

KEY = RankingKey("squash", "singles", "senior_women", "2026")


@pytest.mark.parametrize(
    ("score", "state"),
    [
        ((11, 9), GameState.SIDE_1_WON),
        ((3, 11), GameState.SIDE_2_WON),
        ((12, 10), GameState.SIDE_1_WON),
        ((15, 17), GameState.SIDE_2_WON),
        ((11, 10), GameState.IN_PROGRESS),
        ((10, 10), GameState.IN_PROGRESS),
        ((7, 4), GameState.IN_PROGRESS),
        ((14, 10), GameState.IMPOSSIBLE),
        ((12, 5), GameState.IMPOSSIBLE),
    ],
)
def test_par_11_game_states(score: tuple[int, int], state: GameState) -> None:
    assert rules.game_state(*score) is state


def _match(*scores: tuple[int, int], outcome: str = "completed") -> dict[str, object]:
    return {"games": [{"side_1": a, "side_2": b} for a, b in scores], "outcome": outcome}


@pytest.mark.parametrize(
    ("payload", "pointers"),
    [
        (_match((11, 10), (11, 5), (11, 3)), {"/games/0"}),
        (_match((11, 1), (11, 2), (11, 3), (11, 4)), {"/games/3"}),
        (_match((11, 1), (11, 2)), {"/games"}),
        (_match((11, 0), outcome="walkover"), {"/games"}),
        (_match((11, 7), (14, 10), outcome="retired"), {"/games/1"}),
        (_match((11, 7), (5, 3), (11, 2), outcome="retired"), {"/games/1"}),
        (_match((11, 1), (11, 2), (11, 3), outcome="retired"), {"/outcome"}),
        ({"games": [], "outcome": "finished"}, {"/outcome"}),
    ],
)
def test_match_problems_point_at_the_game(payload: dict[str, object], pointers: set[str]) -> None:
    assert {issue.pointer for issue in plugin.validate_match(payload, 1)} == pointers


def test_a_conduct_award_may_end_mid_game() -> None:
    assert plugin.validate_match(_match((11, 4), (2, 6), outcome="conduct"), 1) == []


def test_unknown_match_schema_version() -> None:
    [issue] = plugin.validate_match(_match((11, 1), (11, 1), (11, 1)), 2)
    assert "unknown squash match schema version 2" in issue.message


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            {"placement_round": "QF", "matches_won": 4},
            "a player who finished QF won at most 3 matches",
        ),
        ({"placement_round": "W", "matches_won": 0}, "the winner of a draw won at least the final"),
    ],
)
def test_placement_rules(payload: dict[str, object], message: str) -> None:
    [issue] = plugin.validate(payload, 1, "singles")
    assert (issue.pointer, issue.message) == ("/matches_won", message)


def test_unknown_discipline_and_version_are_reported() -> None:
    assert (
        plugin.validate({"placement_round": "W"}, 1, "doubles")[0].message
        == "unknown squash discipline 'doubles'"
    )
    assert (
        "unknown squash result schema version 9"
        in plugin.validate({"placement_round": "W"}, 9, "singles")[0].message
    )


def test_performance_is_the_placement_best_first() -> None:
    assert plugin.performance({"placement_round": "W"}, 1) == Performance(
        1, "placement", Direction.LOWER_IS_BETTER
    )
    assert plugin.performance({"placement_round": "R64"}, 1).value == 7


@pytest.mark.parametrize(
    ("placement", "level", "points"),
    [
        ("W", CompetitionLevel.LOCAL, 100),
        ("W", CompetitionLevel.NATIONAL, 200),
        ("F", CompetitionLevel.CONTINENTAL, 280),
        ("QF", CompetitionLevel.WORLD, 280),
        ("R64", CompetitionLevel.NATIONAL, 10),
    ],
)
def test_points_table(placement: str, level: CompetitionLevel, points: int) -> None:
    assert rules.result_points(placement, level) == points


@pytest.mark.parametrize(
    ("placement", "tier", "points"),
    [
        ("W", "world_championship", 1200),
        ("W", "world_tour_finals", 1000),
        ("W", "diamond", 1000),
        ("W", "satellite", 100),
        ("W", "platinum", 800),
        ("F", "gold", 420),
        ("SF", "silver", 250),
        ("QF", "bronze", 140),
        ("W", "copper", 300),
        ("W", "challenger_30", 300),
        ("W", "challenger_20", 300),
        ("W", "challenger_15", 200),
        ("W", "challenger_9", 200),
        ("W", "challenger_6", 100),
        ("W", "challenger_3", 100),
    ],
)
def test_a_psa_tier_replaces_the_level_factor(placement: str, tier: str, points: int) -> None:
    assert rules.result_points(placement, CompetitionLevel.WORLD, tier) == points


def test_schema_v2_takes_a_tier_and_v1_does_not() -> None:
    assert plugin.validate({"placement_round": "W", "tier": "gold"}, 2, "singles") == []
    assert plugin.validate({"placement_round": "W", "tier": "gold"}, 1, "singles") != []
    assert plugin.current_schema_version == 2
    assert plugin.csv_mapping().schema_version == 2


def _result(
    athlete: int, result: int, placement: str, level: CompetitionLevel, month: int = 1
) -> RankingInput:
    return RankingInput(
        UUID(int=athlete),
        UUID(int=result),
        plugin.performance({"placement_round": placement}, 1),
        date(2026, month, 1),
        competition_level=level,
        payload={"placement_round": placement},
    )


def test_only_the_best_four_results_count_and_the_best_result_is_kept() -> None:
    national = CompetitionLevel.NATIONAL
    results = [
        _result(1, 11, "R16", national, 1),  # 40
        _result(1, 12, "W", national, 2),  # 200, the best result
        _result(1, 13, "SF", national, 3),  # 100
        _result(1, 14, "QF", national, 4),  # 70
        _result(1, 15, "QF", national, 5),  # 70, the fourth counted
        _result(1, 16, "R32", national, 6),  # 20, not counted
    ]

    [entry] = plugin.rank(results, KEY)

    assert entry.performance == Performance(440, "points", Direction.HIGHER_IS_BETTER)
    assert entry.best_result_id == UUID(int=12)


def test_squash_keeps_no_records() -> None:
    winner = _result(1, 1, "W", CompetitionLevel.WORLD)
    assert plugin.is_record(winner, None) is False


def test_categories_cover_seniors_and_every_junior_age_group() -> None:
    keys = [category.key for category in plugin.categories]

    assert keys[:2] == ["senior_men", "senior_women"]
    assert {"u19_boys", "u19_girls", "u11_boys", "u11_girls"} <= set(keys)
    assert next(c for c in plugin.categories if c.key == "u15_girls").name_ar == "ناشئات تحت 15 سنة"
