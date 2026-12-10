"""A small made-up sport and source, so the contract suite always has a subject.

They live in the tests and never ship. Real plug-ins (squash and swimming, build step 6) are found
through entry points and go through exactly the same suite.
"""

import csv
from collections.abc import Iterable, Iterator
from datetime import UTC, date, datetime
from types import MappingProxyType

from abtal.sports.contracts import (
    AthleteIn,
    CategorySpec,
    CsvColumn,
    CsvMapping,
    CsvType,
    Direction,
    DisciplineSpec,
    EventIn,
    FetchTask,
    Gender,
    JsonObject,
    Performance,
    PoliteClient,
    RankedEntry,
    RankingInput,
    RankingKey,
    RateLimit,
    RawDocument,
    StagedMatchIn,
    StagedResultIn,
    ValidationIssue,
)
from abtal.sports.ranking import best_per_athlete, calendar_year_season, standard_ranking
from abtal.sports.schemas import JSON_SCHEMA_DIALECT, validate_against
from abtal.sports.testkit import (
    InvalidPayloadCase,
    ParseCase,
    PayloadCase,
    RankedResult,
    RankingCase,
    RecordCase,
    SeasonCase,
    SourceFixtures,
    SportFixtures,
)

RESULT_V1: JsonObject = {
    "$schema": JSON_SCHEMA_DIALECT,
    "$id": "https://abtal-elnile.example/schemas/example/result/1",
    "title": "Example sprint result, first format",
    "type": "object",
    "additionalProperties": False,
    "required": ["status"],
    "properties": {
        "status": {"enum": ["ok", "dnf", "dsq"]},
        "time_ms": {"type": "integer", "minimum": 1},
    },
}
RESULT_V2: JsonObject = {
    **RESULT_V1,
    "$id": "https://abtal-elnile.example/schemas/example/result/2",
    "title": "Example sprint result, with reaction time",
    "properties": {**RESULT_V1["properties"], "reaction_ms": {"type": "integer", "minimum": 0}},
}


class ExampleSprint:
    key = "example"
    contract_version = 1
    disciplines = (DisciplineSpec("sprint_100m", "100 متر عدو", "100 m sprint"),)
    categories = (
        CategorySpec("senior_women", "سيدات", "Senior women", Gender.WOMEN, "senior"),
        CategorySpec("senior_men", "رجال", "Senior men", Gender.MEN, "senior"),
    )
    schemas = MappingProxyType({1: RESULT_V1, 2: RESULT_V2})
    current_schema_version = 2
    match_schemas = None

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        schema = self.schemas.get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown schema version {schema_version}")]
        issues = validate_against(schema, payload)
        if issues:
            return issues
        # Rules JSON Schema can't express (or that read better in code):
        if payload["status"] == "ok" and "time_ms" not in payload:
            issues.append(ValidationIssue("/time_ms", "a finished race needs time_ms"))
        if payload.get("reaction_ms", 0) >= payload.get("time_ms", float("inf")):
            issues.append(ValidationIssue("/reaction_ms", "must be less than time_ms"))
        return issues

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]:
        return [ValidationIssue("", "the example sport has no matches")]

    def performance(self, payload: JsonObject, schema_version: int) -> Performance | None:
        if payload["status"] != "ok":
            return None
        return Performance(payload["time_ms"], "ms", Direction.LOWER_IS_BETTER)

    def season_of(self, event_date: date) -> str:
        return calendar_year_season(event_date)

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        return standard_ranking(best_per_athlete(entries))

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool:
        return current is None or candidate.performance.beats(current.performance)

    def csv_mapping(self) -> CsvMapping:
        return CsvMapping(
            schema_version=2,
            columns=(
                CsvColumn("status", CsvType.STR, required=True, example="ok"),
                CsvColumn("time_ms", CsvType.INT, required=False, example="11230"),
                CsvColumn("reaction_ms", CsvType.INT, required=False, example="152"),
            ),
            example_discipline="sprint_100m",
        )


class ExampleResultsSource:
    key = "example_results"
    sport_key = "example"
    contract_version = 1
    rate_limit = RateLimit(requests=1, per_seconds=2.0)
    base_url = "https://results.example/api"

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        window = f"since={since.isoformat()}&until={until.isoformat()}"
        return [FetchTask(f"{self.base_url}/results?{window}", "results")]

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        return http.get(task.url)

    def parse(self, doc: RawDocument) -> Iterator[StagedResultIn | StagedMatchIn]:
        for row in csv.DictReader(doc.body.decode().splitlines()):
            payload: JsonObject = {"status": row["status"]}
            if row["time_ms"]:
                payload["time_ms"] = int(row["time_ms"])
            yield StagedResultIn(
                external_key=f"{self.key}:{row['event_id']}:{row['licence']}",
                source_url=doc.url,
                event=EventIn(
                    "Example Open", date.fromisoformat(row["date"]), "sprint_100m", row["category"]
                ),
                athlete=AthleteIn(
                    name_en=row["athlete"], nation="EGY", external_id=f"example:{row['licence']}"
                ),
                rank=int(row["rank"]) if row["rank"] else None,
                payload=payload,
                schema_version=2,
            )


sport = ExampleSprint()
source = ExampleResultsSource()

SPORT_FIXTURES = SportFixtures(
    sport="example",
    valid=(
        PayloadCase(
            "fast",
            {"status": "ok", "time_ms": 10950, "reaction_ms": 140},
            2,
            Performance(10950, "ms", Direction.LOWER_IS_BETTER),
        ),
        PayloadCase(
            "steady",
            {"status": "ok", "time_ms": 11230},
            2,
            Performance(11230, "ms", Direction.LOWER_IS_BETTER),
        ),
        PayloadCase(
            "first_format",
            {"status": "ok", "time_ms": 11500},
            1,
            Performance(11500, "ms", Direction.LOWER_IS_BETTER),
        ),
        PayloadCase("did_not_finish", {"status": "dnf"}, 2, None),
    ),
    invalid=(
        InvalidPayloadCase(
            "unknown_field", {"status": "ok", "time_ms": 11000, "wind": 2}, 2, frozenset({""})
        ),
        InvalidPayloadCase(
            "negative_time", {"status": "ok", "time_ms": -5}, 2, frozenset({"/time_ms"})
        ),
        InvalidPayloadCase("finished_without_time", {"status": "ok"}, 2, frozenset({"/time_ms"})),
        InvalidPayloadCase(
            "reaction_after_finish",
            {"status": "ok", "time_ms": 900, "reaction_ms": 950},
            2,
            frozenset({"/reaction_ms"}),
        ),
        InvalidPayloadCase(
            "first_format_has_no_reaction",
            {"status": "ok", "time_ms": 11000, "reaction_ms": 150},
            1,
            frozenset({""}),
        ),
    ),
    best_first=("fast", "steady", "first_format"),
    seasons=(SeasonCase(date(2026, 1, 1), "2026"), SeasonCase(date(2025, 12, 31), "2025")),
    records=(
        RecordCase(candidate="fast", current="steady", is_record=True),
        RecordCase(candidate="steady", current="fast", is_record=False),
        RecordCase(candidate="steady", current=None, is_record=True),
    ),
    rankings=(
        RankingCase(
            "each athlete's best time counts",
            results=(
                RankedResult("mona", "steady"),
                RankedResult("mona", "fast"),
                RankedResult("salma", "first_format"),
                RankedResult("hana", "steady"),
            ),
            expected=((1, "mona"), (2, "hana"), (3, "salma")),
        ),
    ),
)

_PAGE_URL = "https://results.example/api/results?since=2026-01-01&until=2026-03-31"
_PAGE = RawDocument(
    url=_PAGE_URL,
    status=200,
    content_type="text/csv",
    body=(
        b"event_id,date,category,athlete,licence,rank,status,time_ms\n"
        b"e1,2026-03-14,senior_women,Mariam Adel,EGY-0042,1,ok,11230\n"
        b"e1,2026-03-14,senior_women,Nour Samy,EGY-0077,,dnf,\n"
    ),
    fetched_at=datetime(2026, 3, 15, 9, 0, tzinfo=UTC),
)
_EVENT = EventIn("Example Open", date(2026, 3, 14), "sprint_100m", "senior_women")

SOURCE_FIXTURES = SourceFixtures(
    source="example_results",
    since=date(2026, 1, 1),
    until=date(2026, 3, 31),
    pages={_PAGE_URL: _PAGE},
    parse_cases=(
        ParseCase(
            "a finisher and a DNF",
            _PAGE,
            (
                StagedResultIn(
                    "example_results:e1:EGY-0042",
                    _PAGE_URL,
                    _EVENT,
                    AthleteIn(name_en="Mariam Adel", nation="EGY", external_id="example:EGY-0042"),
                    1,
                    {"status": "ok", "time_ms": 11230},
                    2,
                ),
                StagedResultIn(
                    "example_results:e1:EGY-0077",
                    _PAGE_URL,
                    _EVENT,
                    AthleteIn(name_en="Nour Samy", nation="EGY", external_id="example:EGY-0077"),
                    None,
                    {"status": "dnf"},
                    2,
                ),
            ),
        ),
    ),
)
