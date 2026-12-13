"""Pentathlon rules JSON Schema can't express (API contracts): the total adds up, and a finished
pentathlete scored in every discipline of the format.

``total_points`` = every discipline's points + fencing bonus points - penalty points. Only a
finished result (``status`` ok) must add up and be complete: someone who didn't finish or was
eliminated has points only for what they did.
"""

from collections.abc import Mapping
from typing import Any, Final

from abtal.sports.contracts import ValidationIssue

# Each format's disciplines, by result schema version (domain model: "UIPM publishes points per
# discipline"): before 2009 shooting and running apart; 2009 to 2024 the laser run with riding;
# from 2025 the obstacle course instead of riding.
FORMATS: Final[Mapping[int, tuple[str, ...]]] = {
    1: ("fencing", "swimming", "riding", "shooting", "running"),
    2: ("fencing", "riding", "swimming", "laser_run"),
    3: ("fencing", "obstacle", "swimming", "laser_run"),
}


def result_issues(payload: Mapping[str, Any], schema_version: int) -> list[ValidationIssue]:
    if payload["status"] != "ok":
        return []
    disciplines = FORMATS[schema_version]
    missing = [d for d in disciplines if d not in payload]
    if missing:
        return [
            ValidationIssue(f"/{d}", f"a finished pentathlete has points for {d}") for d in missing
        ]
    expected = (
        sum(payload[d]["points"] for d in disciplines)
        + payload["fencing"].get("bonus_points", 0)
        - payload.get("penalty_points", 0)
    )
    if payload["total_points"] != expected:
        return [
            ValidationIssue(
                "/total_points",
                f"the disciplines add up to {expected} (points + bonus - penalties), "
                f"not {payload['total_points']}",
            )
        ]
    return []


def match_issues(payload: Mapping[str, Any]) -> list[ValidationIssue]:
    """A one-touch bout: the winner scored the touch. A double defeat (both hit, or time ran
    out) and a walkover have no winner's touch."""
    side_1, side_2 = payload["touches"]["side_1"], payload["touches"]["side_2"]
    outcome = payload["outcome"]
    if outcome == "completed" and side_1 == side_2:
        return [ValidationIssue("/touches", "a completed bout has a winner")]
    if outcome == "walkover" and (side_1 or side_2):
        return [ValidationIssue("/touches", "a walkover is not fenced: no touches")]
    return []
