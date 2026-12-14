"""Pentathlon's own rules beyond the contract suite: totals that add up, formats by version."""

import pytest

from abtal_sport_pentathlon import plugin, rules
from abtal_sport_pentathlon.fixtures import LASER_RUN_FORMAT, OBSTACLE_WINNER

pytestmark = pytest.mark.unit


def test_each_format_has_its_disciplines() -> None:
    assert rules.FORMATS[3] == ("fencing", "obstacle", "swimming", "laser_run")
    assert "riding" in rules.FORMATS[2]
    assert {"shooting", "running"} <= set(rules.FORMATS[1])


def test_new_results_use_the_obstacle_format() -> None:
    assert plugin.current_schema_version == 3
    assert plugin.csv_mapping().schema_version == 3


def test_a_wrong_total_names_what_it_should_be() -> None:
    [issue] = plugin.validate({**OBSTACLE_WINNER, "total_points": 1}, 3, "individual")
    assert issue.message == "the disciplines add up to 1452 (points + bonus - penalties), not 1"


def test_a_result_keeps_the_version_it_was_published_with() -> None:
    assert plugin.validate(LASER_RUN_FORMAT, 2, "individual") == []
    assert plugin.validate(LASER_RUN_FORMAT, 3, "individual") != []  # riding isn't in v3


def test_unfinished_results_need_not_add_up() -> None:
    dnf = {
        "status": "dnf",
        "total_points": 560,
        "fencing": {"points": 250},
        "obstacle": {"points": 300},
    }
    assert plugin.validate(dnf, 3, "individual") == []
    assert plugin.performance(dnf, 3) is None


def test_unknown_versions_are_reported() -> None:
    assert "version 4" in plugin.validate(OBSTACLE_WINNER, 4, "individual")[0].message
    bout = {"touches": {"side_1": 1, "side_2": 0}, "outcome": "completed"}
    assert "version 2" in plugin.validate_match(bout, 2)[0].message
