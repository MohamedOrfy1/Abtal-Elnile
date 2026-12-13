"""Fencing rules JSON Schema can't express: placings that fit the round and the field, bouts that
end where fencing bouts end, and the ranking points.

A direct-elimination bout is fenced to 15 touches, a pool bout to 5. Time can run out first, so
the winner may have fewer, but a completed bout always has a winner: fencing has no draws (a tie
at time is settled by priority, and the winner's score is shown one touch ahead).
"""

from collections.abc import Iterable, Mapping
from typing import Any, Final

from abtal.sports.contracts import CompetitionLevel, ValidationIssue

TARGET: Final = {"pool": 5, "elimination": 15}

# The placings each round covers: both losing semi-finalists are 3rd; a table of N loses N/2.
ROUND_PLACINGS: Final[Mapping[str, tuple[int, int]]] = {
    "W": (1, 1),
    "F": (2, 2),
    "SF": (3, 3),
    "T8": (5, 8),
    "T16": (9, 16),
    "T32": (17, 32),
    "T64": (33, 64),
    "T128": (65, 128),
    "T256": (129, 256),
}

# The ranking points table. PROVISIONAL, like squash's: placeholders for the Egyptian Fencing
# Federation's own table. A placing scores by its bracket, weighed by the competition's level.
BRACKET_POINTS: Final = ((1, 100), (2, 70), (3, 50), (8, 35), (16, 20), (32, 10), (64, 5))
OTHER_POINTS: Final = 2
LEVEL_FACTOR: Final = {
    CompetitionLevel.LOCAL: 1,
    CompetitionLevel.NATIONAL: 2,
    CompetitionLevel.CONTINENTAL: 4,
    CompetitionLevel.WORLD: 8,
}
RESULTS_COUNTED: Final = 4


def result_issues(payload: Mapping[str, Any]) -> list[ValidationIssue]:
    issues = []
    placement: int = payload["placement"]
    field_size: int | None = payload.get("field_size")
    round_reached: str | None = payload.get("round_reached")
    if field_size is not None and placement > field_size:
        issues.append(
            ValidationIssue("/placement", f"placed {placement} in a field of {field_size}")
        )
    if round_reached is not None and round_reached in ROUND_PLACINGS:
        low, high = ROUND_PLACINGS[round_reached]
        if not low <= placement <= high:
            where = f"{low}" if low == high else f"{low} to {high}"
            issues.append(
                ValidationIssue(
                    "/placement", f"a fencer out in {round_reached} places {where}, not {placement}"
                )
            )
    if round_reached == "pool" and placement <= ROUND_PLACINGS["T8"][1]:  # the top 8 fenced on
        issues.append(
            ValidationIssue(
                "/round_reached", f"placing {placement} means the fencer left the pools"
            )
        )
    return issues


def match_issues(payload: Mapping[str, Any]) -> list[ValidationIssue]:
    side_1, side_2 = payload["touches"]["side_1"], payload["touches"]["side_2"]
    target = TARGET[payload["format"]]
    outcome = payload["outcome"]
    if outcome == "walkover":
        if side_1 or side_2:
            return [ValidationIssue("/touches", "a walkover is not fenced: no touches")]
        return []
    issues = []
    if max(side_1, side_2) > target:
        issues.append(
            ValidationIssue("/touches", f"a {payload['format']} bout ends at {target} touches")
        )
    if outcome == "completed" and side_1 == side_2:
        issues.append(
            ValidationIssue("/touches", "a completed bout has a winner: fencing has no draws")
        )
    return issues


def bracket_points(placement: int) -> int:
    for last, points in BRACKET_POINTS:
        if placement <= last:
            return points
    return OTHER_POINTS


def result_points(placement: int, level: CompetitionLevel) -> int:
    return bracket_points(placement) * LEVEL_FACTOR[level]


def counted(points: Iterable[int]) -> list[int]:
    return sorted(points, reverse=True)[:RESULTS_COUNTED]
