"""The competitions domain: competitions and the events (draws, races) inside them.

The sport catalog (sports, disciplines, categories) comes from the sport plug-ins; a competition
and its events may only use what the catalog holds. Plain data and rules only.
"""

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from uuid import UUID

from abtal.sports.contracts import CompetitionLevel

__all__ = ["CompetitionLevel"]

COUNTRY_CODE = re.compile(r"[A-Z]{3}")  # ISO 3166-1 alpha-3: EGY


class Round(StrEnum):
    HEAT = "heat"
    SEMI = "semi"
    FINAL = "final"
    DRAW = "draw"  # a whole knockout draw, where placements are the result (squash)


class CompetitionsError(Exception):
    """A rule of the competitions domain was broken; the message says which."""


class InvalidCompetitionError(CompetitionsError):
    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(f"{field}: {message}")


class CompetitionNotFoundError(CompetitionsError):
    pass


class UnknownInCatalogError(CompetitionsError):
    """A sport, discipline or category the sport plug-ins don't declare."""


@dataclass(frozen=True)
class NewCompetition:
    sport_key: str
    name_en: str
    level: CompetitionLevel
    start_date: date
    end_date: date
    name_ar: str | None = None
    city: str | None = None
    country: str = "EGY"  # ISO 3166-1 alpha-3


@dataclass(frozen=True)
class Competition:
    id: UUID
    sport_key: str
    name_ar: str | None
    name_en: str
    level: CompetitionLevel
    start_date: date
    end_date: date
    city: str | None
    country: str


@dataclass(frozen=True)
class NewEvent:
    discipline_key: str
    category_key: str
    round: Round
    event_date: date


@dataclass(frozen=True)
class Event:
    id: UUID
    competition_id: UUID
    sport_key: str
    discipline_key: str
    category_id: UUID
    round: Round
    event_date: date


@dataclass(frozen=True)
class CatalogCounts:
    sports: int
    disciplines: int
    categories: int


def check_new_competition(new: NewCompetition) -> None:
    if not new.name_en.strip():
        raise InvalidCompetitionError("name_en", "a competition needs an English name")
    if new.end_date < new.start_date:
        raise InvalidCompetitionError("end_date", "must be on or after start_date")
    if not COUNTRY_CODE.fullmatch(new.country):
        raise InvalidCompetitionError(
            "country", f"{new.country!r} is not a three-letter code like EGY"
        )


def check_event_date(competition: Competition, event_date: date) -> None:
    if not competition.start_date <= event_date <= competition.end_date:
        raise InvalidCompetitionError(
            "event_date",
            f"{event_date} is outside the competition "
            f"({competition.start_date} to {competition.end_date})",
        )
