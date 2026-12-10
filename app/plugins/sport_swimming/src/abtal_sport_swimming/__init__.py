"""The swimming sport plug-in (ADR-001): one timed swim per result.

- Performance is the final time in milliseconds, lower is better; a DQ, DNS or DNF has none.
- The national ranking is each swimmer's best time in the season, per discipline and category.
- A national record is a time strictly faster than the current record for the same discipline.
"""

import json
from collections.abc import Iterable, Mapping
from datetime import date
from importlib.resources import files
from itertools import pairwise
from types import MappingProxyType
from typing import Any

from abtal.sports.contracts import (
    CategorySpec,
    CsvColumn,
    CsvMapping,
    CsvType,
    Direction,
    Gender,
    JsonObject,
    Performance,
    RankedEntry,
    RankingInput,
    RankingKey,
    ValidationIssue,
)
from abtal.sports.ranking import best_per_athlete, calendar_year_season, standard_ranking
from abtal.sports.schemas import validate_against
from abtal_sport_swimming.events import EVENTS, SwimEvent

__all__ = ["SwimmingPlugin", "plugin"]


def _schema(name: str) -> JsonObject:
    schema: JsonObject = json.loads(
        files(__package__).joinpath("schemas", name).read_text(encoding="utf-8")
    )
    return schema


def swim_issues(payload: Mapping[str, Any], event: SwimEvent) -> list[ValidationIssue]:
    """Rules that need the event: the pool for the course, splits for the distance, and status."""
    issues = []
    status = payload["status"]
    time_ms: int | None = payload.get("time_ms")
    splits: list[int] = payload.get("splits_ms", [])

    if payload["pool_length_m"] != event.pool_length_m:
        issues.append(
            ValidationIssue(
                "/pool_length_m", f"{event.key} is swum in a {event.pool_length_m} m pool"
            )
        )
    if status == "ok" and time_ms is None:
        issues.append(ValidationIssue("/time_ms", "a finished swim needs time_ms"))
    if status == "dns":
        issues += [
            ValidationIssue(f"/{field}", f"a swimmer who didn't start has no {field}")
            for field in ("time_ms", "reaction_ms", "splits_ms")
            if field in payload
        ]

    most_splits = event.distance_m // payload["pool_length_m"]
    if len(splits) > most_splits:
        issues.append(
            ValidationIssue(
                "/splits_ms", f"a {event.distance_m} m swim has at most {most_splits} splits"
            )
        )
    for index, (before, after) in enumerate(pairwise(splits), start=1):
        if after <= before:
            issues.append(
                ValidationIssue(
                    f"/splits_ms/{index}", "split times are cumulative and must increase"
                )
            )
    if time_ms is not None:
        issues += [
            ValidationIssue(f"/splits_ms/{index}", "a split can't come after the final time")
            for index, split in enumerate(splits)
            if split > time_ms
        ]
        if payload.get("reaction_ms", 0) >= time_ms:
            issues.append(
                ValidationIssue("/reaction_ms", "the reaction time must be shorter than the swim")
            )
    return issues


class SwimmingPlugin:
    key = "swimming"
    contract_version = 1
    disciplines = tuple(event.spec() for event in EVENTS.values())
    categories = (
        CategorySpec("senior_men", "رجال", "Men", Gender.MEN, "senior"),
        CategorySpec("senior_women", "سيدات", "Women", Gender.WOMEN, "senior"),
        CategorySpec("junior_men", "ناشئين", "Junior men", Gender.MEN, "junior"),
        CategorySpec("junior_women", "ناشئات", "Junior women", Gender.WOMEN, "junior"),
        CategorySpec("senior_mixed", "مختلط", "Mixed", Gender.MIXED, "senior"),
    )
    schemas: Mapping[int, JsonObject] = MappingProxyType({1: _schema("result.v1.json")})
    current_schema_version = 1
    match_schemas = None

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        schema = self.schemas.get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown swimming result schema version {schema_version}")]
        event = EVENTS.get(discipline)
        if event is None:
            return [ValidationIssue("", f"unknown swimming discipline {discipline!r}")]
        return validate_against(schema, payload) or swim_issues(payload, event)

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]:
        return [ValidationIssue("", "swimming has no head-to-head matches")]

    def performance(self, payload: JsonObject, schema_version: int) -> Performance | None:
        if payload["status"] != "ok":
            return None
        return Performance(payload["time_ms"], "ms", Direction.LOWER_IS_BETTER)

    def season_of(self, event_date: date) -> str:
        return calendar_year_season(event_date)

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        """Each swimmer's best time; equal times share a rank."""
        return standard_ranking(best_per_athlete(entries))

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool:
        """Strictly faster than the record; equalling it doesn't take it."""
        return current is None or candidate.performance.beats(current.performance)

    def csv_mapping(self) -> CsvMapping:
        return CsvMapping(
            schema_version=1,
            columns=(
                CsvColumn(
                    "status",
                    CsvType.STR,
                    required=True,
                    example="ok",
                    description="ok, dq, dns or dnf",
                ),
                CsvColumn(
                    "pool_length_m",
                    CsvType.INT,
                    required=True,
                    example="50",
                    description="25 or 50",
                ),
                CsvColumn(
                    "time_ms",
                    CsvType.INT,
                    required=False,
                    example="49870",
                    description="Final time in milliseconds",
                ),
                CsvColumn("reaction_ms", CsvType.INT, required=False, example="640"),
                CsvColumn(
                    "splits_ms",
                    CsvType.INT_LIST,
                    required=False,
                    example="23910;49870",
                    description="Cumulative splits, separated by ;",
                ),
            ),
            example_discipline="100_free_lcm",
        )


plugin = SwimmingPlugin()
