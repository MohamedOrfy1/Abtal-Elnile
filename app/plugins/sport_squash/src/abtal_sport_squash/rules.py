"""Squash rules JSON Schema can't express: PAR-11 game scores, best of five, and the ranking points.

A game is won by the first to 11 points with a two-point lead (11-9, 12-10, 15-13). A match is won
by the first to three games. A retired or conduct match may end mid-game, but never with a score a
real game couldn't reach (14-10 would have ended at 12-10).
"""

from collections.abc import Iterable, Mapping
from enum import Enum
from typing import Any

from abtal.sports.contracts import CompetitionLevel, ValidationIssue

GAMES_TO_WIN_MATCH = 3
POINTS_TO_WIN_GAME = 11
WIN_BY = 2  # a game is won by two clear points

# Best placement first; a placement's position doubles as its performance value (1 = won the draw).
PLACEMENTS = ("W", "F", "SF", "QF", "R16", "R32", "R64")

# Most matches a player can have won before finishing at each placement, in a draw of 64.
MAX_MATCHES_WON = {"W": 6, "F": 5, "SF": 4, "QF": 3, "R16": 2, "R32": 1, "R64": 0}

# The ranking points table. PROVISIONAL: the PRD asks for "a points table for squash" without
# numbers, so these are placeholders to replace with the Egyptian Squash Federation's own table.
PLACEMENT_POINTS = {"W": 100, "F": 70, "SF": 50, "QF": 35, "R16": 20, "R32": 10, "R64": 5}
LEVEL_FACTOR = {
    CompetitionLevel.LOCAL: 1,
    CompetitionLevel.NATIONAL: 2,
    CompetitionLevel.CONTINENTAL: 4,
    CompetitionLevel.WORLD: 8,
}
# A PSA draw's tier (result schema v2) replaces the level factor: a Challenger 3 is not a Platinum.
# PROVISIONAL like the table above. Challengers are named by their prize money in thousands of US
# dollars (challenger_15), so they're weighed by size.
TIER_FACTOR = {
    "world_championship": 12,
    "world_tour_finals": 10,
    "diamond": 10,  # the top World Events tier since 2024-25 (Egyptian Open, British Open)
    "platinum": 8,
    "gold": 6,
    "silver": 5,
    "bronze": 4,
    "copper": 3,
    "satellite": 1,  # WSF & PSA Satellite events
}
CHALLENGER_FACTORS = ((20, 3), (9, 2), (0, 1))  # (prize money from, factor): 20k+, 9k+, the rest
RESULTS_COUNTED = 4  # an athlete's best four results in the season


class GameState(Enum):
    SIDE_1_WON = 1
    SIDE_2_WON = 2
    IN_PROGRESS = 0
    IMPOSSIBLE = -1


def game_state(side_1: int, side_2: int) -> GameState:
    high, low = max(side_1, side_2), min(side_1, side_2)
    finished = (high == POINTS_TO_WIN_GAME and low <= POINTS_TO_WIN_GAME - WIN_BY) or (
        high > POINTS_TO_WIN_GAME and high - low == WIN_BY
    )
    if finished:
        return GameState.SIDE_1_WON if side_1 > side_2 else GameState.SIDE_2_WON
    # Unfinished: nobody has reached 11 yet, or both are 10+ and neither leads by two.
    if high < POINTS_TO_WIN_GAME or (low >= POINTS_TO_WIN_GAME - 1 and high - low < WIN_BY):
        return GameState.IN_PROGRESS
    return GameState.IMPOSSIBLE


def match_issues(payload: Mapping[str, Any]) -> list[ValidationIssue]:
    games: list[dict[str, int]] = payload["games"]
    outcome: str = payload["outcome"]
    if outcome == "walkover":
        return [ValidationIssue("/games", "a walkover has no games")] if games else []

    issues: list[ValidationIssue] = []
    won = {1: 0, 2: 0}
    for index, game in enumerate(games):
        where = f"/games/{index}"
        score = f"{game['side_1']}-{game['side_2']}"
        if max(won.values()) == GAMES_TO_WIN_MATCH:
            issues.append(ValidationIssue(where, "the match was already won before this game"))
            break
        state = game_state(game["side_1"], game["side_2"])
        if state is GameState.IMPOSSIBLE:
            issues.append(
                ValidationIssue(
                    where, f"{score} can't happen: a game ends at 11 with a two-point lead"
                )
            )
        elif state is GameState.IN_PROGRESS and (outcome == "completed" or index < len(games) - 1):
            issues.append(
                ValidationIssue(where, f"{score} is not a finished game: first to 11, win by two")
            )
        elif state in (GameState.SIDE_1_WON, GameState.SIDE_2_WON):
            won[state.value] += 1

    if not issues and outcome == "completed" and max(won.values()) != GAMES_TO_WIN_MATCH:
        issues.append(
            ValidationIssue("/games", "a completed match ends when a player wins three games")
        )
    if not issues and outcome in ("retired", "conduct") and max(won.values()) == GAMES_TO_WIN_MATCH:
        issues.append(
            ValidationIssue(
                "/outcome",
                "the match was already decided (a player won three games); use completed",
            )
        )
    return issues


def result_issues(payload: Mapping[str, Any]) -> list[ValidationIssue]:
    placement: str = payload["placement_round"]
    matches_won: int | None = payload.get("matches_won")
    if matches_won is None:
        return []
    if matches_won > MAX_MATCHES_WON[placement]:
        return [
            ValidationIssue(
                "/matches_won",
                f"a player who finished {placement} won at most "
                f"{MAX_MATCHES_WON[placement]} matches",
            )
        ]
    if placement == "W" and matches_won == 0:
        return [ValidationIssue("/matches_won", "the winner of a draw won at least the final")]
    return []


def result_points(placement: str, level: CompetitionLevel, tier: str | None = None) -> int:
    """Points for a placement, weighed by the draw's PSA tier when known, else by its level."""
    factor = LEVEL_FACTOR[level] if tier is None else tier_factor(tier)
    return PLACEMENT_POINTS[placement] * factor


def tier_factor(tier: str) -> int:
    if tier in TIER_FACTOR:
        return TIER_FACTOR[tier]
    prize = int(tier.removeprefix("challenger_"))  # the schema allows nothing else
    return next(factor for start, factor in CHALLENGER_FACTORS if prize >= start)


def placement_value(placement: str) -> int:
    return PLACEMENTS.index(placement) + 1


def counted(points: Iterable[int]) -> list[int]:
    """The points that count towards a season total: the best four."""
    return sorted(points, reverse=True)[:RESULTS_COUNTED]
