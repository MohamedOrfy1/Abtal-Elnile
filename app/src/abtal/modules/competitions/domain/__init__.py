"""The competitions domain: competitions, the events (draws, races) inside them, and results.

The sport catalog (sports, disciplines, categories) comes from the sport plug-ins; a competition
and its events may only use what the catalog holds. A result is published once and never changed:
a correction is a new result that supersedes it (CLAUDE.md invariant). Plain data and rules only.
"""

import re
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from uuid import UUID

from abtal.sports.contracts import CompetitionLevel, JsonObject, Performance, ValidationIssue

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


class EventNotFoundError(CompetitionsError):
    pass


class InvalidResultError(CompetitionsError):
    """The payload breaks the sport's rules, or the rank is impossible."""

    def __init__(self, issues: list[ValidationIssue]) -> None:
        self.issues = issues
        super().__init__("; ".join(f"{i.pointer or '/'}: {i.message}" for i in issues))


class ResultNotFoundError(CompetitionsError):
    pass


class ResultNotPublishedError(CompetitionsError):
    """Only a published result can be corrected or retracted: a superseded one was replaced (act on
    its correction instead), and a retracted one is withdrawn for good."""


class ResultStatus(StrEnum):
    PUBLISHED = "published"
    SUPERSEDED = "superseded"  # replaced by a correction, which points back at it
    RETRACTED = "retracted"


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
class NewResult:
    event_id: UUID
    athlete_id: UUID
    rank: int | None  # None for a swimmer who was disqualified or didn't finish
    payload: JsonObject
    schema_version: int
    source_url: str  # where a curator can check it (every result points to its source)
    # The stored copy of the page it was read from, when an adapter fetched it (record_snapshot);
    # otherwise the result points to its source_url.
    source_document_id: UUID | None = None


@dataclass(frozen=True)
class SourceSnapshot:
    """A page as an adapter fetched it, kept unchanged in the document store as evidence."""

    url: str  # the page as fetched (results read from it may link somewhere more precise)
    storage_key: str  # where the document store keeps the bytes
    content_hash: str  # SHA-256 of the bytes
    fetched_at: datetime


@dataclass(frozen=True)
class ResultCorrection:
    """The corrected result in full: its rank and payload (and new evidence, if any). It is
    published as a new result that supersedes the old one, which never changes."""

    rank: int | None
    payload: JsonObject
    source_url: str | None = None  # None keeps the old result's source


@dataclass(frozen=True)
class Result:
    id: UUID
    event_id: UUID
    athlete_id: UUID
    rank: int | None
    payload: JsonObject
    schema_version: int
    performance: Performance | None
    status: ResultStatus
    supersedes_id: UUID | None
    source_document_id: UUID
    published_by: str  # the editor's Keycloak subject
    published_at: datetime
    retraction_reason: str | None = None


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


def same_competition_name(a: str, b: str) -> bool:
    """ "National Championships 2026" and "national  championships 2026" name one competition."""
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


def check_rank(rank: int | None) -> None:
    if rank is not None and rank < 1:
        raise InvalidResultError([ValidationIssue("/rank", f"{rank} is not a placing (1 or more)")])


def check_event_date(competition: Competition, event_date: date) -> None:
    if not competition.start_date <= event_date <= competition.end_date:
        raise InvalidCompetitionError(
            "event_date",
            f"{event_date} is outside the competition "
            f"({competition.start_date} to {competition.end_date})",
        )
