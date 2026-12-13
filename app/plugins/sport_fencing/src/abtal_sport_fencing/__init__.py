"""The fencing sport plug-in (ADR-001): a fencer's placing in an individual event, and bouts.

- A result is the final placing out of the field, best first; ``round_reached`` says where the
  fencer went out (both losing semi-finalists place 3rd, as in every FIE event).
- A match is a bout: a pool bout to 5 touches or a direct-elimination bout to 15.
- The national ranking is a points table: each placing scores by its bracket and the
  competition's level, and a fencer's best four results in the season count. PROVISIONAL.
- Fencing keeps no national records.
- Individual events only in v1: team events need team entries (domain model), not built yet.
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
from abtal_sport_fencing import rules

__all__ = ["FencingPlugin", "plugin"]


def _schema(name: str) -> JsonObject:
    schema: JsonObject = json.loads(
        files(__package__).joinpath("schemas", name).read_text(encoding="utf-8")
    )
    return schema


# Egyptian usage for the weapons (design system: "Sport terms").
WEAPONS = (
    ("sabre", "سلاح السابر", "Sabre"),
    ("epee", "سلاح سيف المبارزة", "Épée"),
    ("foil", "سلاح الشيش", "Foil"),
)
CATEGORIES = (
    CategorySpec("senior_men", "رجال", "Men", Gender.MEN, "senior"),
    CategorySpec("senior_women", "سيدات", "Women", Gender.WOMEN, "senior"),
    CategorySpec("junior_men", "ناشئين تحت 20 سنة", "Junior men (U20)", Gender.MEN, "u20"),
    CategorySpec("junior_women", "ناشئات تحت 20 سنة", "Junior women (U20)", Gender.WOMEN, "u20"),
    CategorySpec("cadet_men", "ناشئين تحت 17 سنة", "Cadet men (U17)", Gender.MEN, "u17"),
    CategorySpec("cadet_women", "ناشئات تحت 17 سنة", "Cadet women (U17)", Gender.WOMEN, "u17"),
)


class FencingPlugin:
    key = "fencing"
    contract_version = 1
    disciplines = tuple(
        DisciplineSpec(f"{weapon}_individual", f"{ar} · فردي", f"{en} individual")
        for weapon, ar, en in WEAPONS
    )
    categories = CATEGORIES
    schemas: Mapping[int, JsonObject] = MappingProxyType({1: _schema("result.v1.json")})
    current_schema_version = 1
    match_schemas: Mapping[int, JsonObject] | None = MappingProxyType({1: _schema("match.v1.json")})

    def validate(
        self, payload: JsonObject, schema_version: int, discipline: str
    ) -> list[ValidationIssue]:
        schema = self.schemas.get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown fencing result schema version {schema_version}")]
        if discipline not in {spec.key for spec in self.disciplines}:
            return [ValidationIssue("", f"unknown fencing discipline {discipline!r}")]
        return validate_against(schema, payload) or rules.result_issues(payload)

    def validate_match(self, payload: JsonObject, schema_version: int) -> list[ValidationIssue]:
        schema = (self.match_schemas or {}).get(schema_version)
        if schema is None:
            return [ValidationIssue("", f"unknown fencing match schema version {schema_version}")]
        return validate_against(schema, payload) or rules.match_issues(payload)

    def performance(self, payload: JsonObject, schema_version: int) -> Performance:
        return Performance(payload["placement"], "placement", Direction.LOWER_IS_BETTER)

    def season_of(self, event_date: date) -> str:
        return calendar_year_season(event_date)

    def rank(self, entries: Iterable[RankingInput], key: RankingKey) -> list[RankedEntry]:
        """Sum of each fencer's best four results by the points table; ties share a rank."""
        scored: dict[UUID, list[tuple[int, RankingInput]]] = defaultdict(list)
        for entry in entries:
            points = rules.result_points(entry.payload["placement"], entry.competition_level)
            scored[entry.athlete_id].append((points, entry))
        totals = []
        for athlete_id, results in scored.items():
            results.sort(key=lambda pe: (-pe[0], pe[1].achieved_on, str(pe[1].result_id)))
            best = results[0][1]
            totals.append(
                RankingInput(
                    athlete_id=athlete_id,
                    result_id=best.result_id,
                    performance=Performance(
                        sum(rules.counted(p for p, _ in results)),
                        "points",
                        Direction.HIGHER_IS_BETTER,
                    ),
                    achieved_on=best.achieved_on,
                )
            )
        return standard_ranking(totals)

    def is_record(self, candidate: RankingInput, current: RankingInput | None) -> bool:
        return False  # fencing has rankings and bouts, not national records

    def csv_mapping(self) -> CsvMapping:
        return CsvMapping(
            schema_version=1,
            columns=(
                CsvColumn(
                    "placement",
                    CsvType.INT,
                    required=True,
                    example="3",
                    description="Final placing",
                ),
                CsvColumn(
                    "field_size",
                    CsvType.INT,
                    required=False,
                    example="207",
                    description="Fencers in the event",
                ),
                CsvColumn(
                    "round_reached",
                    CsvType.STR,
                    required=False,
                    example="SF",
                    description="W, F, SF, T8, T16, T32, T64, T128, T256 or pool",
                ),
                CsvColumn(
                    "pool.victories",
                    CsvType.INT,
                    required=False,
                    example="5",
                    description="Pool wins",
                ),
                CsvColumn(
                    "pool.defeats",
                    CsvType.INT,
                    required=False,
                    example="1",
                    description="Pool losses",
                ),
            ),
            example_discipline="sabre_individual",
        )


plugin = FencingPlugin()
