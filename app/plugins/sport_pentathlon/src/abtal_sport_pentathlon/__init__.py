"""The modern pentathlon sport plug-in (ADR-001): one result per pentathlete per event, with the
points of each discipline, in whichever format the event used.

- Three result schemas, one per format (ADR-002: a format change is a new schema version): v1
  before 2009, v2 from 2009 to 2024 (laser run, riding), v3 from 2025 (obstacle course). Results
  keep the version they were published with; new ones use v3.
- Performance is ``total_points``, higher is better; a result that didn't finish has none.
- The national ranking is each pentathlete's best total in the season. A season uses one format,
  so its totals compare.
- No national records: totals from different formats don't compare, so a "record" would only say
  which format was easier.
- Fencing bouts are matches (the one-touch ranking and bonus rounds); not ranked.
"""

import json
from collections.abc import Iterable, Mapping
from datetime import date
from importlib.resources import files
from types import MappingProxyType

from abtal.sports.contracts import (
    CategorySpec,
    CsvColumn,
    CsvMapping,
    CsvType,
    Direction,
    DisciplineSpec,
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
from abtal_sport_pentathlon import rules

__all__ = ["PentathlonPlugin", "plugin"]


def _schema(name: str) -> JsonObject:
    schema: JsonObject = json.loads(
        files(__package__).joinpath("schemas", name).read_text(encoding="utf-8")
    )
    return schema


CATEGORIES = (
    CategorySpec("senior_men", "رجال", "Men", Gender.MEN, "senior"),
    CategorySpec("senior_women", "سيدات", "Women", Gender.WOMEN, "senior"),
    CategorySpec("junior_men", "ناشئين تحت 22 سنة", "Junior men (U22)", Gender.MEN, "u22"),
    CategorySpec("junior_women", "ناشئات تحت 22 سنة", "Junior women (U22)", Gender.WOMEN, "u22"),
    CategorySpec("youth_men", "شباب تحت 19 سنة", "Youth men (U19)", Gender.MEN, "u19"),
    CategorySpec("youth_women", "شابات تحت 19 سنة", "Youth women (U19)", Gender.WOMEN, "u19"),
    CategorySpec("senior_mixed", "مختلط", "Mixed", Gender.MIXED, "senior"),
)


def _timed(discipline: str, points: str, time: str | None = None) -> tuple[CsvColumn, ...]:
    columns = [
        CsvColumn(f"{discipline}.points", CsvType.INT, required=False, example=points,
                  description=f"{discipline.replace('_', ' ')} points")
    ]  # fmt: skip
    if time is not None:
        columns.append(
            CsvColumn(f"{discipline}.time_ms", CsvType.INT, required=False, example=time,
                      description=f"{discipline.replace('_', ' ')} time in milliseconds")
        )  # fmt: skip
    return tuple(columns)


class PentathlonPlugin:
    key = "pentathlon"
    contract_version = 1
    disciplines = (DisciplineSpec("individual", "فردي", "Individual"),)
    categories = CATEGORIES
    schemas: Mapping[int, JsonObject] = MappingProxyType(
        {v: _schema(f"result.v{v}.json") for v in (1, 2, 3)}
    )
    current_schema_version = 3
    match_schemas: Mapping[int, JsonObject] | None = MappingProxyType({1: _schema("match.v1.json")})

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        schema = self.schemas.get(schema_version)
        if schema is None:
            return [
                ValidationIssue("", f"unknown pentathlon result schema version {schema_version}")
            ]
        if discipline not in {spec.key for spec in self.disciplines}:
            return [ValidationIssue("", f"unknown pentathlon discipline {discipline!r}")]
        return validate_against(schema, payload) or rules.result_issues(payload, schema_version)

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]:
        schema = (self.match_schemas or {}).get(schema_version)
        if schema is None:
            return [
                ValidationIssue("", f"unknown pentathlon match schema version {schema_version}")
            ]
        return validate_against(schema, payload) or rules.match_issues(payload)

    def performance(self, payload: JsonObject, schema_version: int) -> Performance | None:
        if payload["status"] != "ok":
            return None
        return Performance(payload["total_points"], "points", Direction.HIGHER_IS_BETTER)

    def season_of(self, event_date: date) -> str:
        return calendar_year_season(event_date)

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        """Each pentathlete's best total in the season; equal totals share a rank."""
        return standard_ranking(best_per_athlete(entries))

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool:
        return False  # totals from different formats don't compare (see the module docstring)

    def csv_mapping(self) -> CsvMapping:
        return CsvMapping(
            schema_version=3,
            columns=(
                CsvColumn("status", CsvType.STR, required=True, example="ok",
                          description="ok, dnf, dns, dsq or eliminated"),
                CsvColumn("total_points", CsvType.INT, required=True, example="1402",
                          description="The final total"),
                CsvColumn("fencing.points", CsvType.INT, required=False, example="250",
                          description="Fencing ranking-round points"),
                CsvColumn("fencing.victories", CsvType.INT, required=False, example="22",
                          description="Ranking-round victories"),
                CsvColumn("fencing.defeats", CsvType.INT, required=False, example="13",
                          description="Ranking-round defeats"),
                CsvColumn("fencing.bonus_points", CsvType.INT, required=False, example="2",
                          description="Bonus-round points"),
                *_timed("obstacle", "300", "28900"),
                *_timed("swimming", "300", "124500"),
                *_timed("laser_run", "550", "690000"),
                CsvColumn("laser_run.handicap_start_ms", CsvType.INT, required=False, example="0",
                          description="Start delay in the handicap start"),
                CsvColumn("penalty_points", CsvType.INT, required=False, example="0",
                          description="Penalties taken off the total"),
            ),
            example_discipline="individual",
        )  # fmt: skip


plugin = PentathlonPlugin()
