"""The squash sport plug-in (ADR-001): one placement per player per draw, and PAR-11 matches.

- A result is where a player finished in a draw (``placement_round``); its performance is that
  placement, best first (1 = won the draw).
- A match is best of five games to 11, win by two; head-to-head history is built from matches.
- The national ranking is a points table: each result scores by placement, weighed by the draw's
  PSA tier when the result has one (schema v2) and by its competition level otherwise; an athlete's
  best four results in the season count. The table is provisional (see rules.py).
- Squash keeps no national records.
"""

import json
from collections import defaultdict
from collections.abc import Iterable, Mapping
from datetime import date
from importlib.resources import files
from types import MappingProxyType
from uuid import UUID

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
from abtal.sports.ranking import calendar_year_season, standard_ranking
from abtal.sports.schemas import validate_against
from abtal_sport_squash import rules

__all__ = ["SquashPlugin", "plugin"]


def _schema(name: str) -> JsonObject:
    schema: JsonObject = json.loads(
        files(__package__).joinpath("schemas", name).read_text(encoding="utf-8")
    )
    return schema


def _juniors() -> list[CategorySpec]:
    categories = []
    for age in (19, 17, 15, 13, 11):
        categories.append(
            CategorySpec(
                f"u{age}_boys", f"ناشئين تحت {age} سنة", f"Under-{age} boys", Gender.MEN, f"u{age}"
            )
        )
        categories.append(
            CategorySpec(
                f"u{age}_girls",
                f"ناشئات تحت {age} سنة",
                f"Under-{age} girls",
                Gender.WOMEN,
                f"u{age}",
            )
        )
    return categories


class SquashPlugin:
    key = "squash"
    contract_version = 1
    disciplines = (DisciplineSpec("singles", "فردي", "Singles"),)
    categories = (
        CategorySpec("senior_men", "رجال", "Men", Gender.MEN, "senior"),
        CategorySpec("senior_women", "سيدات", "Women", Gender.WOMEN, "senior"),
        *_juniors(),
    )
    schemas: Mapping[int, JsonObject] = MappingProxyType(
        {1: _schema("result.v1.json"), 2: _schema("result.v2.json")}
    )
    current_schema_version = 2
    match_schemas: Mapping[int, JsonObject] | None = MappingProxyType({1: _schema("match.v1.json")})

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        schema = self.schemas.get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown squash result schema version {schema_version}")]
        if discipline not in {spec.key for spec in self.disciplines}:
            return [ValidationIssue("", f"unknown squash discipline {discipline!r}")]
        return validate_against(schema, payload) or rules.result_issues(payload)

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]:
        schema = (self.match_schemas or {}).get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown squash match schema version {schema_version}")]
        return validate_against(schema, payload) or rules.match_issues(payload)

    def performance(self, payload: JsonObject, schema_version: int) -> Performance:
        return Performance(
            rules.placement_value(payload["placement_round"]),
            "placement",
            Direction.LOWER_IS_BETTER,
        )

    def season_of(self, event_date: date) -> str:
        return calendar_year_season(event_date)

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        """Sum of each athlete's best four results by the points table; ties share a rank."""
        scored: dict[UUID, list[tuple[int, RankingInput]]] = defaultdict(list)
        for entry in entries:
            points = rules.result_points(
                entry.payload["placement_round"], entry.competition_level, entry.payload.get("tier")
            )
            scored[entry.athlete_id].append((points, entry))
        totals = []
        for athlete_id, results in scored.items():
            # Highest points first; equal points: the earlier result, then the result ID.
            results.sort(key=lambda pe: (-pe[0], pe[1].achieved_on, str(pe[1].result_id)))
            best = results[0][1]
            total = sum(rules.counted(points for points, _ in results))
            totals.append(
                RankingInput(
                    athlete_id=athlete_id,
                    result_id=best.result_id,
                    performance=Performance(total, "points", Direction.HIGHER_IS_BETTER),
                    achieved_on=best.achieved_on,
                )
            )
        return standard_ranking(totals)

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool:
        return False  # squash has rankings and head-to-heads, not national records

    def csv_mapping(self) -> CsvMapping:
        return CsvMapping(
            schema_version=2,
            columns=(
                CsvColumn(
                    "placement_round",
                    CsvType.STR,
                    required=True,
                    example="QF",
                    description="W, F, SF, QF, R16, R32 or R64",
                ),
                CsvColumn(
                    "matches_won",
                    CsvType.INT,
                    required=False,
                    example="3",
                    description="Matches won in the draw",
                ),
                CsvColumn(
                    "tier",
                    CsvType.STR,
                    required=False,
                    example="gold",
                    description="PSA events only: world_championship, world_tour_finals, "
                    "diamond, platinum, gold, silver, bronze, copper, satellite or "
                    "challenger_<prize in $1000s>",
                ),
            ),
            example_discipline="singles",
        )


plugin = SquashPlugin()
