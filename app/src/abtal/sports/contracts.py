"""The plug-in contracts, version 1 (domain model: "Plug-in contracts"; ADR-001).

Plug-ins receive plain data and return plain data. They get no database session and no HTTP
client, except ``SourcePlugin.fetch``, which is handed the runner's rate-limited client. So a
plug-in needs nothing but this module: frozen dataclasses for the data, protocols for the plug-ins.

Version 1 was shaped by squash and swimming (build step 6) and the first source (build step 11),
and frozen at build step 15, once fencing and pentathlon were built against it. One additive
change since, which every v1 plug-in survives: ``parse`` may also yield a ``FetchTask`` to follow
a link (build step 15e, for UIPM's event list). The surface is
recorded in contracts/plugins/contract.v1.json (``abtal.sports.surface``); a breaking change is
version 2.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Any, Literal, Protocol, Self, runtime_checkable
from uuid import UUID

SPORT_CONTRACT_VERSION = 1
SOURCE_CONTRACT_VERSION = 1

type JsonObject = dict[str, Any]
"""A JSON object as Python holds it: a payload, or a JSON Schema."""


class Direction(StrEnum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"


@dataclass(frozen=True, slots=True)
class Performance:
    """A comparable result value: 1512 points (higher is better), 54 210 ms (lower is better)."""

    value: int | float
    unit: str
    direction: Direction

    def beats(self, other: Self) -> bool:
        """Strictly better than ``other``; raises if the two can't be compared."""
        self._check_comparable(other)
        if self.direction is Direction.HIGHER_IS_BETTER:
            return self.value > other.value
        return self.value < other.value

    def sort_key(self) -> int | float:
        """Sorting by this key, ascending, puts the best performance first."""
        return -self.value if self.direction is Direction.HIGHER_IS_BETTER else self.value

    def _check_comparable(self, other: "Performance") -> None:
        if (self.unit, self.direction) != (other.unit, other.direction):
            raise ValueError(f"can't compare {self.unit}/{self.direction} with {other.unit}")


class CompetitionLevel(StrEnum):
    LOCAL = "local"
    NATIONAL = "national"
    CONTINENTAL = "continental"
    WORLD = "world"


class EventRound(StrEnum):
    HEAT = "heat"
    SEMI = "semi"
    FINAL = "final"
    DRAW = "draw"  # a whole knockout draw, as in squash: placements, not a race


class Gender(StrEnum):
    MEN = "m"
    WOMEN = "f"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class DisciplineSpec:
    key: str  # "100_free_lcm", "singles": lower-case, may start with a digit
    name_ar: str
    name_en: str


@dataclass(frozen=True, slots=True)
class CategorySpec:
    key: str  # "senior_women"
    name_ar: str
    name_en: str
    gender: Gender
    age_group: str  # "senior", "junior", "u17"
    weight_class: str | None = None  # only where the sport uses it


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    """One problem in a payload: where (a JSON pointer, "" for the whole payload) and what."""

    pointer: str
    message: str


@dataclass(frozen=True, slots=True)
class RankingKey:
    sport: str
    discipline: str
    category: str
    season: str


@dataclass(frozen=True, slots=True)
class RankingInput:
    """One published result in the ranking window. An athlete may have several: how they combine
    (best time, sum of points...) is the sport's ranking rule."""

    athlete_id: UUID
    result_id: UUID
    performance: Performance
    achieved_on: date
    competition_level: CompetitionLevel = CompetitionLevel.NATIONAL
    payload: JsonObject = field(default_factory=dict)  # for points tables and tie-breaks
    schema_version: int = 1


@dataclass(frozen=True, slots=True)
class RankedEntry:
    rank: int  # tied entries share a rank: 1, 2, 2, 4
    athlete_id: UUID
    best_result_id: UUID  # the result the ranking points back to
    performance: Performance  # what the ranking is ordered by: a best time, a points total...


class CsvType(StrEnum):
    INT = "int"
    FLOAT = "float"
    STR = "str"
    BOOL = "bool"
    INT_LIST = "int_list"  # "26010;28120": semicolon-separated whole numbers


@dataclass(frozen=True, slots=True)
class CsvColumn:
    """A sport column in the import CSV, named after its payload path (dots for nesting)."""

    name: str  # "fencing.points"
    type: CsvType
    required: bool
    example: str  # shown in the downloadable template
    description: str = ""


@dataclass(frozen=True, slots=True)
class CsvMapping:
    schema_version: int  # imports always use the sport's current schema version
    columns: tuple[CsvColumn, ...]
    example_discipline: str  # the discipline of the template's example row


@dataclass(frozen=True, slots=True)
class RateLimit:
    requests: int
    per_seconds: float  # RateLimit(1, 2.0): one request every two seconds


@dataclass(frozen=True, slots=True)
class FetchTask:
    url: str
    kind: str  # what the page is, e.g. "event-results"
    external_id: str | None = None


@dataclass(frozen=True, slots=True)
class RawDocument:
    url: str
    status: int
    content_type: str
    body: bytes
    fetched_at: datetime


@dataclass(frozen=True, slots=True)
class AthleteIn:
    """An athlete as the source wrote them. Matching to real athletes is the core's job."""

    name_en: str | None = None
    name_ar: str | None = None
    birth_date: date | None = None
    nation: str | None = None  # IOC code, "EGY": sources stage Egyptian athletes only
    club: str | None = None
    external_id: str | None = (
        None  # "<id source>:<id>", e.g. "uipm:EGY-0042", "enwiki:Mostafa_Asal"
    )


@dataclass(frozen=True, slots=True)
class EventIn:
    competition_name_en: str
    event_date: date
    discipline: str  # a DisciplineSpec key of the source's sport
    category: str  # a CategorySpec key of the source's sport
    competition_name_ar: str | None = None
    city: str | None = None
    country: str | None = None
    competition_level: CompetitionLevel = CompetitionLevel.NATIONAL
    round: EventRound = EventRound.FINAL


@dataclass(frozen=True, slots=True)
class StagedResultIn:
    """One result as a source gives it, for an athlete representing Egypt (``athlete.nation``
    "EGY"): the platform is about Egyptian athletes, so a source leaves everyone else out."""

    external_key: str  # "<source key>:<the source's own id>", unique across all sources
    source_url: str
    event: EventIn
    athlete: AthleteIn
    rank: int | None
    payload: JsonObject
    schema_version: int


@dataclass(frozen=True, slots=True)
class StagedMatchIn:
    external_key: str
    source_url: str
    event: EventIn
    round: str  # "R32", "QF", "SF", "F"
    order_in_round: int
    sides: tuple[AthleteIn, AthleteIn]
    winner_side: Literal[1, 2] | None
    payload: JsonObject
    schema_version: int


class PoliteClient(Protocol):
    """The runner's HTTP client: robots.txt, the source's rate limit and retries are built in."""

    def get(self, url: str) -> RawDocument: ...


@runtime_checkable
class SportPlugin(Protocol):
    """Everything sport-specific: result shapes, validation, performance, ranking, records, CSV."""

    @property
    def key(self) -> str: ...
    @property
    def contract_version(self) -> int: ...
    @property
    def disciplines(self) -> Sequence[DisciplineSpec]: ...
    @property
    def categories(self) -> Sequence[CategorySpec]: ...
    @property
    def schemas(self) -> Mapping[int, JsonObject]:
        """Result JSON Schemas (draft 2020-12) by schema version. Old versions stay forever."""

    @property
    def current_schema_version(self) -> int: ...
    @property
    def match_schemas(self) -> Mapping[int, JsonObject] | None:
        """Match JSON Schemas for head-to-head sports (squash, fencing bouts); None otherwise."""

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        """The schema plus any rule JSON Schema can't express, some of which depend on the
        discipline (a 50 m pool for ``100_free_lcm``). Empty means valid."""

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]: ...

    def performance(self, payload: JsonObject, schema_version: int) -> Performance | None:
        """The comparable value of a valid result; None when it has none (DNF, DSQ...)."""

    def season_of(self, event_date: date) -> str: ...

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        """Every published result in the window in; one entry per athlete out, best first.
        Must not depend on the order of ``entries``."""

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool: ...

    def csv_mapping(self) -> CsvMapping: ...


@runtime_checkable
class SourcePlugin(Protocol):
    """One public data source: what to fetch, how, and how to read what comes back."""

    @property
    def key(self) -> str: ...
    @property
    def sport_key(self) -> str: ...
    @property
    def contract_version(self) -> int: ...
    @property
    def rate_limit(self) -> RateLimit: ...

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        """The pages holding results from ``since`` to ``until`` (both included). Depends on the
        dates alone, never on today's date, so a run can be repeated and tested."""

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        """The only place a plug-in touches the network, and only through ``http``."""

    def parse(self, doc: RawDocument) -> Iterable[StagedResultIn | StagedMatchIn | FetchTask]:
        """What the page holds. A ``FetchTask`` asks the runner to fetch another page this one
        links to, such as a list's event pages or its next page; the runner keeps to this page's
        site, fetches each URL once per run and stops following after a cap (build step 15e)."""
