"""The shared contract every sport plug-in must pass (CLAUDE.md: Testing; domain model)."""

from datetime import date
from itertools import pairwise
from uuid import NAMESPACE_URL, UUID, uuid5

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from abtal.sports.contracts import RankingInput, RankingKey
from abtal.sports.registry import build_registry
from abtal.sports.schemas import example_row, payload_from_row, validate_against
from abtal.sports.testkit import InvalidPayloadCase, PayloadCase, RankedResult, SportFixtures
from tests.contract.plugins.cases import SportCase

pytestmark = pytest.mark.contract


def _fixtures(case: SportCase) -> SportFixtures:
    assert case.fixtures is not None, (
        f"sport {case.plugin.key!r} ships no contract fixtures: add an 'abtal.contract_fixtures' "
        "entry point (see abtal.sports.testkit)"
    )
    return case.fixtures


def _by_name(case: SportCase) -> dict[str, PayloadCase]:
    return {payload_case.name: payload_case for payload_case in _fixtures(case).valid}


def _ranking_input(case: SportCase, payload_case: PayloadCase) -> RankingInput:
    performance = case.plugin.performance(payload_case.payload, payload_case.schema_version)
    assert performance is not None, f"{payload_case.name} has no performance to rank"
    return RankingInput(
        athlete_id=uuid5(NAMESPACE_URL, f"{case.plugin.key}/athlete/{payload_case.name}"),
        result_id=uuid5(NAMESPACE_URL, f"{case.plugin.key}/result/{payload_case.name}"),
        performance=performance,
        achieved_on=date(2026, 1, 1),
        payload=payload_case.payload,
        schema_version=payload_case.schema_version,
    )


def _discipline(case: SportCase, payload_case: PayloadCase | InvalidPayloadCase) -> str:
    return payload_case.discipline or case.plugin.disciplines[0].key


def _athlete_id(case: SportCase, athlete: str) -> UUID:
    return uuid5(NAMESPACE_URL, f"{case.plugin.key}/athlete/{athlete}")


def _ranked_input(
    case: SportCase, named: dict[str, PayloadCase], n: int, result: RankedResult
) -> RankingInput:
    payload_case = named[result.case]
    performance = case.plugin.performance(payload_case.payload, payload_case.schema_version)
    assert performance is not None, f"{result.case} has no performance to rank"
    return RankingInput(
        athlete_id=_athlete_id(case, result.athlete),
        result_id=uuid5(
            NAMESPACE_URL, f"{case.plugin.key}/result/{n}/{result.athlete}/{result.case}"
        ),
        performance=performance,
        achieved_on=result.on,
        competition_level=result.level,
        payload=payload_case.payload,
        schema_version=payload_case.schema_version,
    )


def _rankable(case: SportCase) -> list[RankingInput]:
    return [
        _ranking_input(case, payload_case)
        for payload_case in _fixtures(case).valid
        if payload_case.performance is not None
    ]


def _key(case: SportCase) -> RankingKey:
    plugin = case.plugin
    return RankingKey(plugin.key, plugin.disciplines[0].key, plugin.categories[0].key, "2026")


def test_passes_the_start_up_checks(sport_case: SportCase) -> None:
    build_registry(sports=[sport_case.plugin])


def test_ships_contract_fixtures(sport_case: SportCase) -> None:
    assert _fixtures(sport_case).sport == sport_case.plugin.key


def test_every_schema_version_has_a_valid_fixture(sport_case: SportCase) -> None:
    covered = {payload_case.schema_version for payload_case in _fixtures(sport_case).valid}
    missing = set(sport_case.plugin.schemas) - covered
    assert not missing, (
        f"no valid fixture for schema versions {sorted(missing)}: old results must still load"
    )


def test_valid_fixtures_pass_the_schema_and_the_plugin(sport_case: SportCase) -> None:
    plugin = sport_case.plugin
    for payload_case in _fixtures(sport_case).valid:
        schema = plugin.schemas[payload_case.schema_version]
        assert validate_against(schema, payload_case.payload) == [], payload_case.name
        issues = plugin.validate(
            payload_case.payload, payload_case.schema_version, _discipline(sport_case, payload_case)
        )
        assert issues == [], (payload_case.name, issues)


def test_invalid_fixtures_are_rejected_where_expected(sport_case: SportCase) -> None:
    plugin = sport_case.plugin
    assert _fixtures(sport_case).invalid, "ship at least one invalid fixture"
    for bad in _fixtures(sport_case).invalid:
        found = plugin.validate(bad.payload, bad.schema_version, _discipline(sport_case, bad))
        pointers = {issue.pointer for issue in found}
        assert bad.pointers <= pointers, (
            f"{bad.name}: expected issues at {sorted(bad.pointers)}, got {sorted(pointers)}"
        )


def test_performance_matches_the_fixtures(sport_case: SportCase) -> None:
    for payload_case in _fixtures(sport_case).valid:
        actual = sport_case.plugin.performance(payload_case.payload, payload_case.schema_version)
        assert actual == payload_case.performance, payload_case.name


def test_performance_orders_the_fixtures_best_first(sport_case: SportCase) -> None:
    named = _by_name(sport_case)
    order = _fixtures(sport_case).best_first
    assert len(order) >= 2, "best_first needs at least two fixtures to prove the ordering"
    performances = [_ranking_input(sport_case, named[name]).performance for name in order]
    for (better, worse), names in zip(pairwise(performances), pairwise(order), strict=True):
        assert better.beats(worse), f"{names[0]} should beat {names[1]}"


@settings(max_examples=40, deadline=None)
@given(data=st.data())
def test_rank_does_not_depend_on_input_order(sport_case: SportCase, data: st.DataObject) -> None:
    entries = _rankable(sport_case)
    shuffled = data.draw(st.permutations(entries))
    assert sport_case.plugin.rank(shuffled, _key(sport_case)) == sport_case.plugin.rank(
        entries, _key(sport_case)
    )


def test_rank_lists_everyone_once_best_first(sport_case: SportCase) -> None:
    entries = _rankable(sport_case)
    ranked = sport_case.plugin.rank(entries, _key(sport_case))

    assert sorted(str(entry.athlete_id) for entry in ranked) == sorted(
        str(entry.athlete_id) for entry in entries
    )
    assert ranked[0].rank == 1
    for earlier, later in pairwise(ranked):
        assert earlier.rank <= later.rank
        assert not later.performance.beats(earlier.performance)
        if later.performance == earlier.performance:
            assert later.rank == earlier.rank


def test_season_of_matches_the_fixtures(sport_case: SportCase) -> None:
    for season_case in _fixtures(sport_case).seasons:
        assert sport_case.plugin.season_of(season_case.event_date) == season_case.season


def test_is_record_matches_the_fixtures(sport_case: SportCase) -> None:
    named = _by_name(sport_case)
    for record in _fixtures(sport_case).records:
        candidate = _ranking_input(sport_case, named[record.candidate])
        current = _ranking_input(sport_case, named[record.current]) if record.current else None
        assert sport_case.plugin.is_record(candidate, current) is record.is_record, record


def test_csv_template_example_row_builds_a_valid_payload(sport_case: SportCase) -> None:
    mapping = sport_case.plugin.csv_mapping()
    payload, issues = payload_from_row(mapping, example_row(mapping))

    assert issues == []
    assert mapping.example_discipline in {spec.key for spec in sport_case.plugin.disciplines}
    assert (
        sport_case.plugin.validate(payload, mapping.schema_version, mapping.example_discipline)
        == []
    )


def test_ranking_cases_match_the_fixtures(sport_case: SportCase) -> None:
    named = _by_name(sport_case)
    for ranking in _fixtures(sport_case).rankings:
        entries = [
            _ranked_input(sport_case, named, n, result) for n, result in enumerate(ranking.results)
        ]
        ranked = sport_case.plugin.rank(entries, _key(sport_case))
        athletes = {_athlete_id(sport_case, r.athlete): r.athlete for r in ranking.results}
        actual = [(entry.rank, athletes[entry.athlete_id]) for entry in ranked]
        # Tied athletes may come in any (stable) order, so compare the multiset of (rank, athlete).
        assert sorted(actual) == sorted(ranking.expected), ranking.name
        assert [rank for rank, _ in actual] == sorted(rank for rank, _ in actual), "best first"
        best = {entry.result_id for entry in entries}
        assert all(entry.best_result_id in best for entry in ranked), (
            "best_result_id must be one of the inputs"
        )


def test_match_fixtures(sport_case: SportCase) -> None:
    plugin, fixtures = sport_case.plugin, _fixtures(sport_case)
    if plugin.match_schemas is None:
        assert not fixtures.valid_matches, "match fixtures for a sport without match schemas"
        return
    assert fixtures.valid_matches, "a head-to-head sport must ship valid match fixtures"
    covered = {match.schema_version for match in fixtures.valid_matches}
    assert set(plugin.match_schemas) <= covered, "every match schema version needs a valid fixture"
    for match in fixtures.valid_matches:
        assert plugin.validate_match(match.payload, match.schema_version) == [], match.name
    for match in fixtures.invalid_matches:
        assert plugin.validate_match(match.payload, match.schema_version), match.name
