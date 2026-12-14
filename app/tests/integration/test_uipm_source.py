"""The UIPM source through the real runner and real Postgres: the list page's links to event pages
are followed, every page is kept as its own snapshot, and the Egyptian rows are staged."""

from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import httpx2
import pytest

from abtal import adapter_runner
from abtal.adapter_runner.polite_client import FetchPolicy, PoliteHttpClient, user_agent
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import BatchStatus, StagedFilter
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.documents import FileDocumentStore
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import RateLimit
from abtal.sports.registry import PluginRegistry, load_registry
from abtal_source_uipm.fixtures import CAIRO_2026, CAIRO_URL, LIST_URL, SPRING_2026

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CURATOR = Principal("kc-curator", "curator", frozenset({Role.CURATOR}))
SPRING = (date(2026, 3, 1), date(2026, 5, 31))
ROBOTS = "User-agent: *\nCrawl-delay: 10\nDisallow: /admin/\nDisallow: /search/\n"
NO_RESULTS = b"""<article class="uipm-highlighted-event"><h1>An event</h1>
<time datetime="2026-05-12T00:00:00+00:00">12 May 2026</time></article>
<section class="results-pane">There are no results yet.</section>"""
LAST_LIST_PAGE = b'<div class="view-content"></div><ul class="pager"></ul>'


def _key(url: str) -> tuple[str, frozenset[tuple[str, str]]]:
    """A URL as the site reads it: its path and its query, however the query is encoded."""
    parts = urlsplit(url)
    return parts.path, frozenset(parse_qsl(parts.query))


class FakeUipm:
    def __init__(self) -> None:
        self.pages = {_key(LIST_URL): SPRING_2026.body, _key(CAIRO_URL): CAIRO_2026.body}
        self.requested: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        self.requested.append(url)
        path = urlsplit(url).path
        if path == "/robots.txt":
            return httpx2.Response(200, text=ROBOTS)
        if (body := self.pages.get(_key(url))) is not None:
            return self._html(body)
        if path.startswith("/event/"):
            return self._html(NO_RESULTS)
        return self._html(LAST_LIST_PAGE)  # the list's second page: nothing more

    @staticmethod
    def _html(body: bytes) -> httpx2.Response:
        return httpx2.Response(200, content=body, headers={"content-type": "text/html"})


def snapshots(folder: Path) -> int:
    """Distinct pages kept in the document store (identical bodies share one snapshot)."""
    return len(list(folder.rglob("*.gz")))


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def catalog(db: Database, plugins: PluginRegistry) -> None:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)


@pytest.mark.usefixtures("catalog")
async def test_a_run_follows_the_list_to_each_event_and_stages_the_egyptians(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    site = FakeUipm()
    policy = FetchPolicy(user_agent("https://example.org/contact"), RateLimit(100, 1.0))
    with PoliteHttpClient(
        policy, transport=httpx2.MockTransport(site), sleep=lambda _s: None
    ) as client:
        report = await adapter_runner.run_source(
            plugins.source("uipm"),
            plugins,
            db,
            client=client,
            store=FileDocumentStore(tmp_path),
            since=SPRING[0],
            until=SPRING[1],
        )

    fetched = [_key(url)[0] for url in site.requested]
    assert fetched[:2] == ["/robots.txt", "/past-events"]
    assert fetched.count("/robots.txt") == 1
    assert sorted(path for path in fetched if path.startswith("/event/")) == sorted(
        [
            "/event/polish-open-championships-u19",
            "/event/uipm-2026-pentathlon-world-cup-0",
            "/event/2026-ampc-u19-asian-championships-0",
            "/event/2026-european-cup-junior-u19-u17-u15",
            "/event/2026-south-american-u19-championships",
            "/event/uipm-2026-pentathlon-world-cup-1",
        ]
    )
    assert (report.pages, report.failures) == (8, ())  # two list pages and six events
    batch = report.batch
    assert (batch.status, batch.staged_count, batch.invalid_count) == (BatchStatus.STAGED, 15, 0)
    async with unit_of_work(db) as uow:
        rows = await curation.list_staged(uow, StagedFilter(batch_id=batch.id), CURATOR, limit=50)
    assert {row.entered_by for row in rows} == {"adapter:uipm"}
    assert {row.source_url for row in rows} == {CAIRO_URL}
    assert all(row.validation_errors == () for row in rows)
    assert len({row.source_document_id for row in rows}) == 1  # the Cairo page's own snapshot
    assert snapshots(tmp_path) == 4  # list, last list page, no-results page, Cairo
