"""Start-up checks: a broken plug-in stops the app with every problem listed (ADR-001)."""

from importlib.metadata import EntryPoint
from typing import Any

import pytest

from abtal.sports.contracts import (
    CategorySpec,
    CsvColumn,
    CsvMapping,
    CsvType,
    DisciplineSpec,
    Gender,
    RateLimit,
)
from abtal.sports.registry import (
    SOURCES_GROUP,
    SPORTS_GROUP,
    PluginLoadError,
    UnknownPluginError,
    build_registry,
    load_registry,
)
from abtal.sports.schemas import JSON_SCHEMA_DIALECT
from tests.contract.plugins.example_plugins import ExampleResultsSource, ExampleSprint

pytestmark = pytest.mark.unit

EXAMPLES = "tests.contract.plugins.example_plugins"


def sport_like(**changes: Any) -> ExampleSprint:
    """The example sport with some attributes or methods replaced."""
    variant: type[ExampleSprint] = type("Variant", (ExampleSprint,), {})
    for name, value in changes.items():
        setattr(variant, name, value)
    return variant()


def source_like(**changes: Any) -> ExampleResultsSource:
    variant: type[ExampleResultsSource] = type("SourceVariant", (ExampleResultsSource,), {})
    for name, value in changes.items():
        setattr(variant, name, value)
    return variant()


def problems_of(**kwargs: Any) -> tuple[str, ...]:
    with pytest.raises(PluginLoadError) as raised:
        build_registry(**kwargs)
    return raised.value.problems


def ep(name: str, attribute: str, group: str = SPORTS_GROUP) -> EntryPoint:
    return EntryPoint(name=name, value=f"{EXAMPLES}:{attribute}", group=group)


# ---------------------------------------------------------------- the happy path


def test_good_plugins_are_registered_and_found_by_key() -> None:
    registry = build_registry(sports=[ExampleSprint()], sources=[ExampleResultsSource()])

    assert registry.sport("example").key == "example"
    assert registry.source("example_results").sport_key == "example"
    assert list(registry.sports) == ["example"]


def test_an_unknown_key_names_what_is_installed() -> None:
    registry = build_registry(sports=[ExampleSprint()])

    with pytest.raises(
        UnknownPluginError, match=r"no sport plug-in 'swimming'; installed: \['example'\]"
    ):
        registry.sport("swimming")
    with pytest.raises(UnknownPluginError, match="no source plug-in 'uipm'"):
        registry.source("uipm")


def test_entry_points_are_loaded_by_name() -> None:
    registry = load_registry(
        [ep("example", "sport")], [ep("example_results", "source", SOURCES_GROUP)]
    )

    assert set(registry.sports) == {"example"}
    assert set(registry.sources) == {"example_results"}


def test_installed_plugins_carry_their_package_version() -> None:
    registry = load_registry()

    assert registry.versions["squash"] == registry.versions["swimming"] == "0.1.0"
    assert dict(build_registry(sports=[ExampleSprint()]).versions) == {}  # not from a package


def test_with_nothing_installed_the_registry_is_empty() -> None:
    registry = load_registry([], [])

    assert (dict(registry.sports), dict(registry.sources)) == ({}, {})


# ---------------------------------------------------------------- sport problems

BAD_SCHEMA = {"$schema": JSON_SCHEMA_DIALECT, "type": "object", "required": "status"}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"key": "Example"}, "key 'Example' must match"),
        ({"contract_version": 2}, "contract_version 2 is not supported (supported: [1])"),
        ({"disciplines": ()}, "declares no disciplines"),
        (
            {"disciplines": (DisciplineSpec("a", "أ", "A"), DisciplineSpec("a", "أ", "A"))},
            "discipline key 'a' is declared twice",
        ),
        (
            {"disciplines": (DisciplineSpec("sprint", "", "Sprint"),)},
            "needs both an Arabic and an English name",
        ),
        ({"categories": ("senior",)}, "category 'senior' is not a CategorySpec"),
        (
            {"categories": (CategorySpec("open", "مفتوح", "Open", "x", "senior"),)},  # type: ignore[arg-type]
            "unknown gender 'x'",
        ),
        ({"schemas": {}}, "schemas is empty"),
        ({"schemas": {1: BAD_SCHEMA, 2: BAD_SCHEMA}}, "schemas[1] is not valid JSON Schema"),
        ({"schemas": {0: BAD_SCHEMA}}, "schemas version 0 must be a positive integer"),
        ({"current_schema_version": 3}, "current_schema_version 3 has no schema"),
        ({"match_schemas": {}}, "match_schemas is empty"),
        (
            {"csv_mapping": lambda self: CsvMapping(1, (), "sprint_100m")},
            "csv_mapping targets schema 1, not the current 2",
        ),
        (
            {
                "csv_mapping": lambda self: CsvMapping(
                    2, (CsvColumn("Time", CsvType.INT, True, "1"),), "sprint_100m"
                )
            },
            "CSV column 'Time' must look like",
        ),
        (
            {
                "csv_mapping": lambda self: CsvMapping(
                    2, (CsvColumn("t", CsvType.INT, True, "1"),) * 2, "sprint_100m"
                )
            },
            "CSV column 't' is declared twice",
        ),
        ({"csv_mapping": lambda self: 1 / 0}, "csv_mapping() raised ZeroDivisionError"),
    ],
)
def test_each_sport_problem_is_reported(changes: dict[str, Any], expected: str) -> None:
    problems = problems_of(sports=[sport_like(**changes)])

    assert any(expected in problem for problem in problems), problems
    assert all(problem.startswith("sport ") for problem in problems)


def test_a_sport_missing_members_is_reported_once_with_all_of_them() -> None:
    class Half:
        key = "half"

    [problem] = problems_of(sports=[Half()])

    assert problem.startswith("sport 'half': missing contract_version, disciplines")
    assert "csv_mapping" in problem


def test_every_problem_is_reported_not_just_the_first() -> None:
    broken = sport_like(key="Bad", contract_version=9, disciplines=())

    assert len(problems_of(sports=[broken])) == 3


def test_discipline_keys_may_start_with_a_digit() -> None:
    sport = sport_like(
        disciplines=(DisciplineSpec("100_free_lcm", "100 متر حرة", "100 m freestyle"),)
    )

    assert build_registry(sports=[sport]).sport("example").disciplines[0].key == "100_free_lcm"


def test_good_categories_pass() -> None:
    sport = sport_like(
        categories=(CategorySpec("u17_girls", "ناشئات", "Under-17 girls", Gender.WOMEN, "u17"),)
    )

    assert build_registry(sports=[sport]).sport("example").categories[0].key == "u17_girls"


# ---------------------------------------------------------------- source problems


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"sport_key": "chess"}, "its sport 'chess' is not installed"),
        ({"rate_limit": RateLimit(0, 1.0)}, "rate_limit must be a RateLimit"),
        ({"rate_limit": "1/s"}, "rate_limit must be a RateLimit"),
        ({"contract_version": 0}, "contract_version 0 is not supported"),
    ],
)
def test_each_source_problem_is_reported(changes: dict[str, Any], expected: str) -> None:
    problems = problems_of(sports=[ExampleSprint()], sources=[source_like(**changes)])

    assert any(expected in problem for problem in problems), problems


def test_a_source_missing_members_is_reported() -> None:
    class NoParse:
        key = "noparse"

    [problem] = problems_of(sources=[NoParse()])

    assert problem.startswith("source 'noparse': missing sport_key")


# ---------------------------------------------------------------- entry points


def test_an_entry_point_name_must_match_the_plugin_key() -> None:
    with pytest.raises(PluginLoadError, match="key 'example' differs from its entry point name"):
        load_registry([ep("sprint", "sport")], [])


def test_an_entry_point_naming_a_class_is_reported() -> None:
    with pytest.raises(
        PluginLoadError, match="names the class ExampleSprint; point it at an instance"
    ):
        load_registry([ep("example", "ExampleSprint")], [])


def test_an_entry_point_that_fails_to_import_is_reported() -> None:
    broken = EntryPoint(
        name="squash", value="abtal_sport_squash_missing:plugin", group=SPORTS_GROUP
    )

    with pytest.raises(PluginLoadError, match=r"'squash' .* failed to load: ModuleNotFoundError"):
        load_registry([broken], [])


def test_a_plugin_registered_twice_is_reported() -> None:
    with pytest.raises(PluginLoadError, match="sport 'example': registered twice"):
        load_registry([ep("example", "sport"), ep("example", "sport")], [])


def test_the_error_message_lists_every_problem() -> None:
    error = PluginLoadError(["sport 'a': x", "source 'b': y"])

    assert str(error) == "2 plug-in problem(s):\n- sport 'a': x\n- source 'b': y"
