"""Performance comparison, ranking, JSON Schema checks and CSV rows: the helpers plug-ins use."""

from datetime import date
from uuid import UUID

import pytest
from hypothesis import given
from hypothesis import strategies as st

from abtal.sports.contracts import (
    CsvColumn,
    CsvMapping,
    CsvType,
    Direction,
    Performance,
    RankingInput,
    ValidationIssue,
)
from abtal.sports.ranking import best_per_athlete, calendar_year_season, standard_ranking
from abtal.sports.schemas import (
    JSON_SCHEMA_DIALECT,
    example_row,
    payload_from_row,
    pointer,
    row_from_payload,
    schema_problems,
    validate_against,
)

pytestmark = pytest.mark.unit


def ms(value: int) -> Performance:
    return Performance(value, "ms", Direction.LOWER_IS_BETTER)


def points(value: int) -> Performance:
    return Performance(value, "points", Direction.HIGHER_IS_BETTER)


def entry(n: int, performance: Performance) -> RankingInput:
    return RankingInput(UUID(int=n), UUID(int=1000 + n), performance, date(2026, 1, 1))


# ---------------------------------------------------------------- Performance


def test_lower_is_better_for_times_and_higher_for_points() -> None:
    assert ms(54_210).beats(ms(55_000))
    assert not ms(55_000).beats(ms(54_210))
    assert points(1512).beats(points(1402))
    assert not ms(54_210).beats(ms(54_210))


def test_sort_key_puts_the_best_first_in_both_directions() -> None:
    assert sorted([ms(3), ms(1), ms(2)], key=Performance.sort_key) == [ms(1), ms(2), ms(3)]
    assert sorted([points(1), points(3), points(2)], key=Performance.sort_key) == [
        points(3),
        points(2),
        points(1),
    ]


def test_performances_in_different_units_cannot_be_compared() -> None:
    with pytest.raises(ValueError, match="can't compare"):
        ms(1).beats(points(1))


# ---------------------------------------------------------------- ranking


def test_standard_ranking_shares_ranks_on_ties_and_skips_after_them() -> None:
    ranked = standard_ranking(
        [entry(1, ms(11_000)), entry(2, ms(10_500)), entry(3, ms(11_000)), entry(4, ms(12_000))]
    )

    assert [(r.rank, r.athlete_id.int) for r in ranked] == [(1, 2), (2, 1), (2, 3), (4, 4)]


def test_standard_ranking_accepts_a_tie_break() -> None:
    # Same total; the lower bodyweight wins (weightlifting).
    heavy = RankingInput(
        UUID(int=1), UUID(int=11), points(200), date(2026, 1, 1), payload={"bodyweight_kg": 81.0}
    )
    light = RankingInput(
        UUID(int=2), UUID(int=12), points(200), date(2026, 1, 1), payload={"bodyweight_kg": 79.5}
    )

    ranked = standard_ranking(
        [heavy, light], key=lambda e: (e.performance.sort_key(), e.payload["bodyweight_kg"])
    )

    assert [(r.rank, r.athlete_id.int) for r in ranked] == [(1, 2), (2, 1)]


@given(st.permutations([entry(n, ms(10_000 + (n % 3) * 100)) for n in range(1, 8)]))
def test_standard_ranking_never_depends_on_input_order(entries: list[RankingInput]) -> None:
    reference = [entry(n, ms(10_000 + (n % 3) * 100)) for n in range(1, 8)]
    assert standard_ranking(entries) == standard_ranking(reference)


def test_best_per_athlete_keeps_each_athletes_best_then_earliest_result() -> None:
    first = RankingInput(UUID(int=1), UUID(int=101), ms(11_000), date(2026, 3, 1))
    better = RankingInput(UUID(int=1), UUID(int=102), ms(10_900), date(2026, 5, 1))
    same_later = RankingInput(UUID(int=1), UUID(int=103), ms(10_900), date(2026, 7, 1))
    other = RankingInput(UUID(int=2), UUID(int=201), ms(11_500), date(2026, 4, 1))

    kept = best_per_athlete([first, same_later, better, other])

    assert sorted(entry.result_id.int for entry in kept) == [102, 201]


def test_seasons_are_calendar_years() -> None:
    assert calendar_year_season(date(2026, 12, 31)) == "2026"
    assert calendar_year_season(date(2027, 1, 1)) == "2027"


# ---------------------------------------------------------------- schemas

SCHEMA = {
    "$schema": JSON_SCHEMA_DIALECT,
    "type": "object",
    "additionalProperties": False,
    "required": ["total_points"],
    "properties": {
        "total_points": {"type": "integer", "minimum": 0},
        "fencing": {"type": "object", "properties": {"points": {"type": "integer"}}},
        "splits_ms": {"type": "array", "items": {"type": "integer"}},
    },
}


def test_a_proper_sport_schema_has_no_problems() -> None:
    assert schema_problems(SCHEMA) == []


@pytest.mark.parametrize(
    ("schema", "problem"),
    [
        ({**SCHEMA, "$schema": "http://json-schema.org/draft-07/schema#"}, "must declare"),
        ({**SCHEMA, "type": "array"}, "must describe an object"),
        ({**SCHEMA, "required": "total_points"}, "not valid JSON Schema"),
    ],
)
def test_schema_problems_are_named(schema: dict[str, object], problem: str) -> None:
    assert any(problem in found for found in schema_problems(schema))


def test_validation_reports_json_pointers_sorted() -> None:
    issues = validate_against(
        SCHEMA, {"total_points": -1, "fencing": {"points": "many"}, "extra": 1}
    )

    assert [issue.pointer for issue in issues] == ["", "/fencing/points", "/total_points"]


def test_a_valid_payload_has_no_issues() -> None:
    assert validate_against(SCHEMA, {"total_points": 1402, "fencing": {"points": 250}}) == []


def test_pointers_escape_slashes_and_tildes() -> None:
    assert pointer(["a/b", "c~d", 0]) == "/a~1b/c~0d/0"


# ---------------------------------------------------------------- CSV rows

MAPPING = CsvMapping(
    schema_version=1,
    columns=(
        CsvColumn("total_points", CsvType.INT, required=True, example="1402"),
        CsvColumn("fencing.points", CsvType.INT, required=False, example="250"),
        CsvColumn("time_s", CsvType.FLOAT, required=False, example="61.5"),
        CsvColumn("eliminated", CsvType.BOOL, required=False, example="no"),
        CsvColumn("splits_ms", CsvType.INT_LIST, required=False, example="26010;28120"),
        CsvColumn("note", CsvType.STR, required=False, example="windy"),
    ),
    example_discipline="individual",
)


def test_example_row_builds_a_nested_typed_payload() -> None:
    payload, issues = payload_from_row(MAPPING, example_row(MAPPING))

    assert issues == []
    assert payload == {
        "total_points": 1402,
        "fencing": {"points": 250},
        "time_s": 61.5,
        "eliminated": False,
        "splits_ms": [26010, 28120],
        "note": "windy",
    }


def test_empty_cells_are_left_out_and_other_columns_ignored() -> None:
    payload, issues = payload_from_row(
        MAPPING, {"total_points": " 900 ", "fencing.points": "", "athlete_name_en": "Mariam Adel"}
    )

    assert (payload, issues) == ({"total_points": 900}, [])


@pytest.mark.parametrize(
    ("row", "issue"),
    [
        ({}, ValidationIssue("/total_points", "total_points is required")),
        (
            {"total_points": "1,402"},
            ValidationIssue("/total_points", "total_points: '1,402' is not a whole number"),
        ),
        (
            {"total_points": "1", "time_s": "fast"},
            ValidationIssue("/time_s", "time_s: 'fast' is not a number"),
        ),
        (
            {"total_points": "1", "eliminated": "maybe"},
            ValidationIssue(
                "/eliminated", "eliminated: 'maybe' is not one of yes/no, true/false, 1/0"
            ),
        ),
        (
            {"total_points": "1", "splits_ms": "26010;x"},
            ValidationIssue("/splits_ms", "splits_ms: 'x' is not a whole number"),
        ),
    ],
)
def test_bad_cells_become_issues_at_their_payload_path(
    row: dict[str, str], issue: ValidationIssue
) -> None:
    assert payload_from_row(MAPPING, row)[1] == [issue]


@pytest.mark.parametrize("sport_key", ["squash", "swimming", "fencing", "pentathlon"])
def test_a_payload_written_back_as_a_row_reads_the_same(sport_key: str) -> None:
    from abtal.sports.registry import load_registry  # noqa: PLC0415 - real plug-ins, one test

    mapping = load_registry().sport(sport_key).csv_mapping()
    payload, issues = payload_from_row(mapping, example_row(mapping))

    assert issues == []
    assert payload_from_row(mapping, row_from_payload(mapping, payload)) == (payload, [])
