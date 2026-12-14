"""The adapter runner's failure paths, without a database: one page failing never stops the others,
and a run that can't stage what it fetched exits 1 with the pages still kept."""

import io
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

import httpx2
import pytest
from opentelemetry import trace

from abtal import adapter_runner
from abtal.platform.documents import FileDocumentStore
from abtal.platform.logging import configure_logging
from abtal.platform.settings import LogFormat, Settings
from abtal.sports.contracts import (
    FetchTask,
    PoliteClient,
    RateLimit,
    RawDocument,
    StagedMatchIn,
    StagedResultIn,
)
from abtal.sports.registry import build_registry
from tests.contract.plugins import example_plugins

pytestmark = pytest.mark.unit

UNREACHABLE_POSTGRES = "postgresql+asyncpg://abtal:abtal@127.0.0.1:1/abtal"
WINDOW = (date(2026, 1, 1), date(2026, 3, 31))
PAGE_URL = "https://results.example/api/results?since=2026-01-01&until=2026-03-31"


@dataclass
class Flaky:
    """A source whose first page's fetch crashes and second page can't be parsed."""

    key = "flaky"
    sport_key = "example"
    contract_version = 1
    rate_limit = RateLimit(1, 1.0)

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        return [
            FetchTask("https://flaky.example/a", "page"),
            FetchTask("https://flaky.example/b", "page"),
            FetchTask("https://flaky.example/c", "page"),
        ]

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        if task.url.endswith("/a"):
            raise RuntimeError("bug in fetch")
        return http.get(task.url)

    def parse(self, doc: RawDocument) -> Iterator[StagedResultIn | StagedMatchIn]:
        if doc.url.endswith("/b"):
            raise ValueError("unexpected layout")
        yield from ()


class Pages:
    def get(self, url: str) -> RawDocument:
        return RawDocument(url, 200, "text/html", url.encode(), datetime(2026, 1, 1, tzinfo=UTC))


def test_a_failing_page_never_stops_the_others(tmp_path: Path) -> None:
    store = FileDocumentStore(tmp_path)

    pages, failures = adapter_runner.collect_pages(
        Flaky(),
        Pages(),
        store,
        since=WINDOW[0],
        until=WINDOW[1],
        tracer=trace.get_tracer(__name__),
    )

    assert [page.url for page in pages] == ["https://flaky.example/c"]
    assert failures[0] == "https://flaky.example/a: the plug-in's fetch failed (RuntimeError)"
    assert failures[1].startswith("https://flaky.example/b: could not be parsed (ValueError")
    assert "; kept as flaky/" in failures[1]
    assert len(list(tmp_path.rglob("*.gz"))) == 2  # b and c were kept, a was never fetched


@dataclass
class Lister:
    """A source whose list page links to its event pages (as UIPM's past-events list does)."""

    key = "lister"
    sport_key = "example"
    contract_version = 1
    rate_limit = RateLimit(1, 1.0)

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        return [FetchTask("https://list.example/events", "list")]

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        return http.get(task.url)

    def parse(self, doc: RawDocument) -> Iterator[StagedResultIn | StagedMatchIn | FetchTask]:
        if doc.url.endswith("/events"):
            yield FetchTask("https://list.example/event/a", "event")
            yield FetchTask("https://list.example/event/b", "event")
            yield FetchTask("https://list.example/event/a", "event")  # listed twice
            yield FetchTask("https://list.example/events", "list")  # links back to itself
            yield FetchTask("https://elsewhere.example/event/c", "event")  # another site
            yield FetchTask("http://list.example/event/d", "event")  # not https


def _collect(tmp_path: Path) -> tuple[list[str], list[str]]:
    pages, failures = adapter_runner.collect_pages(
        Lister(),
        Pages(),
        FileDocumentStore(tmp_path),
        since=WINDOW[0],
        until=WINDOW[1],
        tracer=trace.get_tracer(__name__),
    )
    return [page.url for page in pages], failures


def test_links_a_page_asks_for_are_followed_once_on_the_same_site(tmp_path: Path) -> None:
    urls, failures = _collect(tmp_path)

    assert urls == [
        "https://list.example/events",
        "https://list.example/event/a",
        "https://list.example/event/b",
    ]
    assert failures == []


def test_a_run_stops_following_links_at_the_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(adapter_runner, "MAX_FOLLOWED", 1)

    urls, failures = _collect(tmp_path)

    assert urls == ["https://list.example/events", "https://list.example/event/a"]
    assert failures == ["https://list.example/event/b: not followed, the run reached 1 links"]


def test_a_run_that_cannot_stage_exits_1_with_its_pages_kept(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    stream = io.StringIO()
    configure_logging(Settings(log_format=LogFormat.JSON), stream=stream)
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)
    plugins = build_registry(sports=[example_plugins.sport], sources=[example_plugins.source])
    settings = Settings(
        database_url=UNREACHABLE_POSTGRES,
        adapter_contact="https://example.org/contact",
        document_store_dir=tmp_path,
    )

    def site(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/robots.txt":
            return httpx2.Response(404)
        return httpx2.Response(200, content=example_plugins.SOURCE_FIXTURES.pages[PAGE_URL].body)

    exit_code = adapter_runner.run(
        "example_results",
        plugins,
        settings,
        since=WINDOW[0],
        until=WINDOW[1],
        transport=httpx2.MockTransport(site),
    )

    assert exit_code == adapter_runner.EXIT_FAILED
    assert '"adapter.failed"' in stream.getvalue()
    assert len(list(tmp_path.rglob("*.gz"))) == 1
