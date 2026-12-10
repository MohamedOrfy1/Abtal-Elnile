"""Swimming's own rules: events, pools, splits, statuses, best times and records."""

from datetime import date
from uuid import UUID

import pytest

from abtal.sports.contracts import Direction, Performance, RankingInput, RankingKey
from abtal_sport_swimming import plugin
from abtal_sport_swimming.events import EVENTS

pytestmark = pytest.mark.unit


def test_events_cover_both_courses_with_the_right_distances() -> None:
    assert "100_im_scm" in EVENTS
    assert "100_im_lcm" not in EVENTS  # 100 m individual medley is a short-course event only
    assert "4x50_free_scm" in EVENTS
    assert "4x50_free_lcm" not in EVENTS
    assert {"50_free_lcm", "1500_free_lcm", "200_fly_scm", "4x100_medley_lcm"} <= set(EVENTS)
    assert EVENTS["4x200_free_lcm"].distance_m == 800
    assert len(EVENTS) == 43


def test_discipline_names_in_arabic_and_english() -> None:
    names = {spec.key: (spec.name_ar, spec.name_en) for spec in plugin.disciplines}

    assert names["100_free_lcm"] == ("100 متر حرة · حوض 50 متر", "100 m freestyle · long course")
    assert names["4x100_medley_scm"] == (
        "تتابع 4×100 متر متنوع · حوض 25 متر",
        "4×100 m medley relay · short course",
    )


def _issues(payload: dict[str, object], discipline: str = "100_free_lcm") -> dict[str, str]:
    return {issue.pointer: issue.message for issue in plugin.validate(payload, 1, discipline)}


def test_the_pool_must_match_the_course() -> None:
    assert _issues({"status": "ok", "time_ms": 47000, "pool_length_m": 50}, "100_free_scm") == {
        "/pool_length_m": "100_free_scm is swum in a 25 m pool"
    }


def test_split_rules() -> None:
    assert _issues(
        {"status": "ok", "time_ms": 50000, "pool_length_m": 50, "splits_ms": [24000, 24000]}
    ) == {"/splits_ms/1": "split times are cumulative and must increase"}
    assert _issues(
        {"status": "ok", "time_ms": 50000, "pool_length_m": 50, "splits_ms": [12000, 25000, 37000]}
    ) == {"/splits_ms": "a 100 m swim has at most 2 splits"}
    # A 25 m pool allows a split every length.
    assert (
        _issues(
            {
                "status": "ok",
                "time_ms": 47000,
                "pool_length_m": 25,
                "splits_ms": [11000, 23000, 35000, 47000],
            },
            "100_free_scm",
        )
        == {}
    )


def test_status_rules() -> None:
    assert _issues({"status": "ok", "pool_length_m": 50}) == {
        "/time_ms": "a finished swim needs time_ms"
    }
    assert _issues({"status": "dns", "pool_length_m": 50, "reaction_ms": 700}) == {
        "/reaction_ms": "a swimmer who didn't start has no reaction_ms"
    }
    assert _issues({"status": "dnf", "pool_length_m": 50, "splits_ms": [26000]}) == {}
    assert _issues({"status": "dq", "time_ms": 51000, "pool_length_m": 50}) == {}


def test_reaction_time_must_be_shorter_than_the_swim() -> None:
    assert _issues({"status": "ok", "time_ms": 600, "pool_length_m": 50, "reaction_ms": 700}) == {
        "/reaction_ms": "the reaction time must be shorter than the swim"
    }


def test_schema_problems_come_before_the_rules() -> None:
    assert set(_issues({"status": "ok", "time_ms": 0, "pool_length_m": 50})) == {"/time_ms"}


def test_unknown_version_and_matches() -> None:
    assert (
        "unknown swimming result schema version 3"
        in plugin.validate({}, 3, "100_free_lcm")[0].message
    )
    assert "swimming has no head-to-head matches" in plugin.validate_match({}, 1)[0].message


def test_performance_is_the_time_or_nothing() -> None:
    assert plugin.performance({"status": "ok", "time_ms": 48950}, 1) == Performance(
        48950, "ms", Direction.LOWER_IS_BETTER
    )
    assert plugin.performance({"status": "dq", "time_ms": 48000}, 1) is None


def _swim(athlete: int, result: int, time_ms: int) -> RankingInput:
    return RankingInput(
        UUID(int=athlete),
        UUID(int=result),
        Performance(time_ms, "ms", Direction.LOWER_IS_BETTER),
        date(2026, 5, 1),
    )


def test_ranking_uses_each_swimmers_best_time() -> None:
    ranked = plugin.rank(
        [_swim(1, 11, 52000), _swim(1, 12, 49000), _swim(2, 21, 50000)],
        RankingKey("swimming", "100_free_lcm", "senior_women", "2026"),
    )

    assert [(entry.rank, entry.athlete_id.int, entry.best_result_id.int) for entry in ranked] == [
        (1, 1, 12),
        (2, 2, 21),
    ]


def test_equalling_a_record_does_not_take_it() -> None:
    assert plugin.is_record(_swim(1, 1, 49000), _swim(2, 2, 49000)) is False
    assert plugin.is_record(_swim(1, 1, 48990), _swim(2, 2, 49000)) is True
