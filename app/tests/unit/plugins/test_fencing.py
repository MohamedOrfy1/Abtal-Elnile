"""Fencing's own rules beyond the contract suite: the points table and the bout limits."""

import pytest

from abtal.sports.contracts import CompetitionLevel
from abtal_sport_fencing import plugin, rules

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("placement", "points"),
    [(1, 100), (2, 70), (3, 50), (5, 35), (8, 35), (9, 20), (16, 20), (17, 10), (64, 5), (65, 2)],
)
def test_points_by_bracket(placement: int, points: int) -> None:
    assert rules.bracket_points(placement) == points


def test_points_weighed_by_level() -> None:
    assert rules.result_points(1, CompetitionLevel.WORLD) == 800
    assert rules.result_points(3, CompetitionLevel.LOCAL) == 50


def test_both_losing_semi_finalists_place_third() -> None:
    assert plugin.validate({"placement": 3, "round_reached": "SF"}, 1, "foil_individual") == []
    [issue] = plugin.validate({"placement": 4, "round_reached": "SF"}, 1, "foil_individual")
    assert issue.message == "a fencer out in SF places 3, not 4"


def test_a_bout_message_names_its_target() -> None:
    bout = {"format": "pool", "touches": {"side_1": 6, "side_2": 1}, "outcome": "completed"}
    [issue] = plugin.validate_match(bout, 1)
    assert issue.message == "a pool bout ends at 5 touches"


def test_unknown_versions_are_reported() -> None:
    assert "version 9" in plugin.validate({"placement": 1}, 9, "sabre_individual")[0].message
    bout = {"format": "pool", "touches": {"side_1": 5, "side_2": 1}, "outcome": "completed"}
    assert "version 2" in plugin.validate_match(bout, 2)[0].message


def test_the_weapons_in_egyptian_usage() -> None:
    names = {d.key: d.name_ar for d in plugin.disciplines}
    assert names["sabre_individual"].startswith("سلاح السابر")
    assert names["foil_individual"].startswith("سلاح الشيش")
