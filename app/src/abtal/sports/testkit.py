"""What every plug-in ships for the shared contract suite (``app/tests/contract/plugins``).

A plug-in package exposes its fixtures through one more entry point, named like the plug-in::

    [project.entry-points."abtal.contract_fixtures"]
    squash = "abtal_sport_squash.fixtures:FIXTURES"

The suite then proves, for every installed plug-in: its schemas are valid, each fixture payload
validates (old schema versions too), invalid ones are caught where expected, ``performance``
orders the fixtures correctly, ``rank`` doesn't depend on input order, the CSV template's example
row builds a valid payload, and a source parses each saved page into the expected staged results.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from importlib.metadata import EntryPoint, entry_points

from abtal.sports.contracts import (
    CompetitionLevel,
    FetchTask,
    JsonObject,
    Performance,
    RawDocument,
    StagedMatchIn,
    StagedResultIn,
)

FIXTURES_GROUP = "abtal.contract_fixtures"


@dataclass(frozen=True)
class PayloadCase:
    """A valid result payload and the performance it must produce (None: no comparable value).
    ``discipline`` None means the sport's first discipline."""

    name: str
    payload: JsonObject
    schema_version: int
    performance: Performance | None
    discipline: str | None = None


@dataclass(frozen=True)
class InvalidPayloadCase:
    """A payload that must be rejected, with the JSON pointers the issues must include."""

    name: str
    payload: JsonObject
    schema_version: int
    pointers: frozenset[str]
    discipline: str | None = None


@dataclass(frozen=True)
class MatchCase:
    name: str
    payload: JsonObject
    schema_version: int


@dataclass(frozen=True)
class SeasonCase:
    event_date: date
    season: str


@dataclass(frozen=True)
class RecordCase:
    """``candidate`` and ``current`` name PayloadCases; ``current`` None means no record yet."""

    candidate: str
    current: str | None
    is_record: bool


@dataclass(frozen=True)
class RankedResult:
    """One result going into a ranking case: whose, which PayloadCase, at what level."""

    athlete: str
    case: str
    level: CompetitionLevel = CompetitionLevel.NATIONAL
    on: date = date(2026, 6, 1)


@dataclass(frozen=True)
class RankingCase:
    """Results in, expected (rank, athlete) out: proves how the sport combines results."""

    name: str
    results: tuple[RankedResult, ...]
    expected: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class SportFixtures:
    sport: str
    valid: tuple[PayloadCase, ...]
    invalid: tuple[InvalidPayloadCase, ...]
    best_first: tuple[str, ...]  # PayloadCase names, ordered best performance first
    seasons: tuple[SeasonCase, ...]
    records: tuple[RecordCase, ...] = ()
    rankings: tuple[RankingCase, ...] = ()
    valid_matches: tuple[MatchCase, ...] = ()
    invalid_matches: tuple[MatchCase, ...] = ()


@dataclass(frozen=True)
class ParseCase:
    name: str
    document: RawDocument
    expected: tuple[StagedResultIn | StagedMatchIn | FetchTask, ...]  # tasks: links followed


@dataclass(frozen=True)
class SourceFixtures:
    source: str
    since: date  # passed to plan(), with until
    until: date
    pages: Mapping[str, RawDocument]  # saved responses by URL, served by a fake client
    parse_cases: tuple[ParseCase, ...]


type Fixtures = SportFixtures | SourceFixtures


def load_fixtures(eps: list[EntryPoint] | None = None) -> dict[str, Fixtures]:
    """Installed plug-ins' contract fixtures, by plug-in key."""
    found: dict[str, Fixtures] = {}
    for ep in entry_points(group=FIXTURES_GROUP) if eps is None else eps:
        fixtures = ep.load()
        if not isinstance(fixtures, SportFixtures | SourceFixtures):
            raise TypeError(
                f"contract fixtures {ep.name!r} must be SportFixtures or SourceFixtures"
            )
        found[ep.name] = fixtures
    return found
