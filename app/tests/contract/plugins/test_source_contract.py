"""The shared contract every source plug-in must pass (ADR-007; domain model)."""

import re
from urllib.parse import urlsplit

import pytest

from abtal.sports.contracts import FetchTask, RawDocument, StagedMatchIn, StagedResultIn
from abtal.sports.registry import build_registry
from abtal.sports.testkit import SourceFixtures
from tests.contract.plugins.cases import SourceCase

pytestmark = pytest.mark.contract

EXTERNAL_ID = re.compile(r"^[a-z][a-z0-9_]*:\S+$")  # as the curation core checks it


class SavedPages:
    """A PoliteClient that serves saved pages and records what was asked for: no network."""

    def __init__(self, pages: dict[str, RawDocument]) -> None:
        self.pages = pages
        self.requested: list[str] = []

    def get(self, url: str) -> RawDocument:
        self.requested.append(url)
        try:
            return self.pages[url]
        except KeyError:
            raise AssertionError(
                f"fetched {url}, which has no saved page in the fixtures"
            ) from None


def _fixtures(case: SourceCase) -> SourceFixtures:
    assert case.fixtures is not None, (
        f"source {case.plugin.key!r} ships no contract fixtures: add an 'abtal.contract_fixtures' "
        "entry point (see abtal.sports.testkit)"
    )
    return case.fixtures


def _parsed(case: SourceCase) -> list[StagedResultIn | StagedMatchIn]:
    return [
        item
        for parse_case in _fixtures(case).parse_cases
        for item in case.plugin.parse(parse_case.document)
        if not isinstance(item, FetchTask)
    ]


def test_passes_the_start_up_checks(source_case: SourceCase) -> None:
    build_registry(sports=[source_case.sport], sources=[source_case.plugin])


def test_plan_is_repeatable_and_names_https_pages(source_case: SourceCase) -> None:
    fixtures = _fixtures(source_case)
    first = list(source_case.plugin.plan(fixtures.since, fixtures.until))

    assert first, "plan() must list at least one page for the fixture dates"
    assert first == list(source_case.plugin.plan(fixtures.since, fixtures.until))
    assert all(task.url.startswith("https://") for task in first)


def test_fetch_uses_only_the_client_it_is_given(source_case: SourceCase) -> None:
    fixtures = _fixtures(source_case)
    client = SavedPages(dict(fixtures.pages))
    for task in source_case.plugin.plan(fixtures.since, fixtures.until):
        document = source_case.plugin.fetch(task, client)
        assert task.url in client.requested
        assert isinstance(document, RawDocument)


def test_parse_turns_saved_pages_into_the_expected_staged_items(source_case: SourceCase) -> None:
    for parse_case in _fixtures(source_case).parse_cases:
        assert tuple(source_case.plugin.parse(parse_case.document)) == parse_case.expected, (
            parse_case.name
        )


def test_staged_items_fit_the_sport_and_have_unique_source_keys(source_case: SourceCase) -> None:
    sport, key = source_case.sport, source_case.plugin.key
    disciplines = {spec.key for spec in sport.disciplines}
    categories = {spec.key for spec in sport.categories}
    items = _parsed(source_case)
    external_keys = [item.external_key for item in items]

    assert items, "the fixtures must parse into at least one staged item"
    assert len(set(external_keys)) == len(external_keys), "external keys must be unique"
    for item in items:
        assert item.external_key.startswith(f"{key}:"), (
            f"{item.external_key} must start with '{key}:'"
        )
        assert item.event.discipline in disciplines, item.external_key
        assert item.event.category in categories, item.external_key
        if isinstance(item, StagedMatchIn):
            issues = sport.validate_match(item.payload, item.schema_version)
        else:
            issues = sport.validate(item.payload, item.schema_version, item.event.discipline)
        assert issues == [], (item.external_key, issues)


def test_staged_athletes_represent_egypt(source_case: SourceCase) -> None:
    for item in _parsed(source_case):
        if isinstance(item, StagedMatchIn):
            assert "EGY" in {side.nation for side in item.sides}, item.external_key
        else:
            assert item.athlete.nation == "EGY", item.external_key


def test_athlete_ids_name_where_they_come_from(source_case: SourceCase) -> None:
    athletes = [
        athlete
        for item in _parsed(source_case)
        for athlete in (item.sides if isinstance(item, StagedMatchIn) else (item.athlete,))
    ]
    for athlete in athletes:
        if athlete.external_id is not None:
            assert EXTERNAL_ID.fullmatch(athlete.external_id), (
                f"{athlete.external_id!r} must look like '<id source>:<id>', e.g. 'uipm:EGY-0042'"
            )


def test_links_to_follow_stay_on_the_pages_site(source_case: SourceCase) -> None:
    for parse_case in _fixtures(source_case).parse_cases:
        page = urlsplit(parse_case.document.url)
        for item in source_case.plugin.parse(parse_case.document):
            if isinstance(item, FetchTask):
                link = urlsplit(item.url)
                assert link.scheme == "https", item.url
                assert link.netloc == page.netloc, (
                    f"{item.url} leaves {page.netloc}: the runner would not follow it"
                )
