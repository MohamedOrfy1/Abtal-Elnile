"""Adapter runs against real Postgres (ADR-007). A fake Wikipedia (``httpx2.MockTransport``) serves
robots.txt and the saved season page; the run fetches politely, keeps the page as evidence, and
stages its Egyptian placings for curators, who then publish them with the page as provenance."""

import asyncio
import hashlib
import time
from datetime import date
from pathlib import Path
from uuid import UUID

import httpx2
import pytest
from sqlalchemy import func, select, text

from abtal import adapter_runner
from abtal.adapter_runner.polite_client import FetchPolicy, PoliteHttpClient, user_agent
from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import repository as competitions_repo
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import (
    BatchKind,
    BatchStatus,
    MatchStatus,
    ReviewStatus,
    StagedFilter,
    StagedResult,
)
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.documents import FileDocumentStore, snapshot_key
from abtal.platform.events import Actor
from abtal.platform.outbox import envelope_from_row, outbox
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import EventRound, RateLimit
from abtal.sports.registry import PluginRegistry, load_registry
from abtal_source_wikipedia_squash import season_url
from abtal_source_wikipedia_squash.fixtures import DECEMBER_2025, REVISION
from tests.contract.events.contracts import assert_matches_contract

pytestmark = pytest.mark.integration

CURATOR = Principal("kc-curator", "curator", frozenset({Role.CURATOR}))
EDITOR = Principal("kc-editor", "editor", frozenset({Role.EDITOR, Role.CURATOR}))
SEASON_2025 = (date(2025, 8, 1), date(2026, 7, 31))
ROBOTS = "User-agent: *\nDisallow: /w/\nDisallow: /api/\n"
DIGEST = hashlib.sha256(DECEMBER_2025.body).hexdigest()


class FakeWikipedia:
    def __init__(self, robots: str = ROBOTS) -> None:
        self.robots = robots
        self.pages = {season_url(2025): DECEMBER_2025.body}
        self.requested: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        url = str(request.url)
        self.requested.append(url)
        if url.endswith("/robots.txt"):
            return httpx2.Response(200, text=self.robots)
        if url in self.pages:
            return httpx2.Response(
                200, content=self.pages[url], headers={"content-type": "text/html; charset=UTF-8"}
            )
        return httpx2.Response(404, text="Wikipedia does not have an article with this exact name")


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def catalog(db: Database, plugins: PluginRegistry) -> None:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)


def polite(site: FakeWikipedia) -> PoliteHttpClient:
    policy = FetchPolicy(user_agent("https://example.org/contact"), RateLimit(100, 1.0))
    return PoliteHttpClient(policy, transport=httpx2.MockTransport(site), sleep=lambda _s: None)


async def run(
    db: Database,
    plugins: PluginRegistry,
    store: FileDocumentStore,
    site: FakeWikipedia,
    window: tuple[date, date] = SEASON_2025,
) -> adapter_runner.RunReport:
    with polite(site) as client:
        return await adapter_runner.run_source(
            plugins.source("wikipedia_squash"),
            plugins,
            db,
            client=client,
            store=store,
            since=window[0],
            until=window[1],
        )


async def staged_rows(db: Database, batch_id: UUID) -> list[StagedResult]:
    async with unit_of_work(db) as uow:
        return await curation.list_staged(uow, StagedFilter(batch_id=batch_id), CURATOR, limit=100)


# ---------------------------------------------------------------- one run


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_run_stages_the_egyptian_placings_for_review(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    site, store = FakeWikipedia(), FileDocumentStore(tmp_path)

    report = await run(db, plugins, store, site)

    assert site.requested == ["https://en.wikipedia.org/robots.txt", season_url(2025)]
    assert (report.pages, report.failures) == (1, ())
    batch = report.batch
    assert (batch.kind, batch.status, batch.source_key, batch.sport_key) == (
        BatchKind.ADAPTER,
        BatchStatus.STAGED,
        "wikipedia_squash",
        "squash",
    )
    assert (batch.row_count, batch.staged_count, batch.invalid_count, batch.duplicate_count) == (
        23,
        23,
        0,
        0,
    )
    rows = await staged_rows(db, batch.id)
    assert len(rows) == 23
    assert {row.review_status for row in rows} == {ReviewStatus.PENDING}
    assert {row.entered_by for row in rows} == {"adapter:wikipedia_squash"}
    assert {row.source_url for row in rows} == {REVISION}
    assert {row.round for row in rows} == {EventRound.DRAW}
    assert all(row.validation_errors == () for row in rows)
    [document_id] = {row.source_document_id for row in rows}
    assert document_id is not None

    async with db.engine.connect() as connection:
        document = (
            (
                await connection.execute(
                    select(competitions_repo.source_document).where(
                        competitions_repo.source_document.c.id == document_id
                    )
                )
            )
            .mappings()
            .one()
        )
        events = [
            envelope_from_row(row)
            for row in (await connection.execute(select(outbox))).mappings().all()
        ]
    key = snapshot_key("wikipedia_squash", DIGEST)
    # The document is the page as fetched; the rows link to the exact revision for curators.
    assert (document["kind"], document["url"], document["r2_key"], document["content_hash"]) == (
        "snapshot",
        season_url(2025),
        key,
        DIGEST,
    )
    assert store.get(key) == DECEMBER_2025.body
    [completed] = events
    assert_matches_contract(completed)
    assert completed.event_type == "ingestion.batch_completed.v1"
    assert completed.payload == {
        "batch_id": str(batch.id),
        "source_key": "wikipedia_squash",
        "staged": 23,
        "failed": 0,
    }
    async with unit_of_work(db) as uow:
        [created] = await curation_repo.audit_entries(uow.session, "ingestion_batch", batch.id)
    assert created["action"] == "ingestion_batch.created"
    assert created["after"]["pages"] == [season_url(2025)]


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_running_again_stages_nothing_twice(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    store = FileDocumentStore(tmp_path)
    await run(db, plugins, store, FakeWikipedia())

    again = await run(db, plugins, store, FakeWikipedia())

    assert (again.batch.staged_count, again.batch.duplicate_count) == (0, 23)
    async with db.engine.connect() as connection:
        documents = await connection.scalar(
            select(func.count()).select_from(competitions_repo.source_document)
        )
    assert documents == 1  # the same page, kept once


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_player_already_linked_to_their_article_is_matched_at_once(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    async with unit_of_work(db) as uow:
        asal = await athletes.register_athlete(
            uow,
            athletes.NewAthlete(
                athletes.AthleteNames(given_en="Mostafa", family_en="Asal"),
                athletes.AthleteGender.MEN,
            ),
            Actor.system("test"),
        )
        await athletes.link_external_id(uow, asal.id, "enwiki", "Mostafa_Asal")

    report = await run(db, plugins, FileDocumentStore(tmp_path), FakeWikipedia())

    [row] = [
        r for r in await staged_rows(db, report.batch.id) if r.athlete.name_en == "Mostafa Asal"
    ]
    assert (row.match_status, row.athlete_id) == (MatchStatus.CONFIRMED, asal.id)


# ---------------------------------------------------------------- pages that fail


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_missing_page_is_reported_and_the_others_still_staged(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    report = await run(
        db,
        plugins,
        FileDocumentStore(tmp_path),
        FakeWikipedia(),
        (date(2025, 8, 1), date(2026, 12, 10)),
    )

    [failure] = report.failures
    assert failure == f"{season_url(2026)}: HTTP 404"
    assert (report.pages, report.batch.status, report.batch.staged_count) == (
        1,
        BatchStatus.STAGED,
        23,
    )
    assert report.batch.error == failure


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_page_that_cannot_be_read_is_kept_for_the_fix(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    site, store = FakeWikipedia(), FileDocumentStore(tmp_path)
    moved = b"<html><body><p>This page has moved.</p></body></html>"
    site.pages[season_url(2025)] = moved

    report = await run(db, plugins, store, site)

    [failure] = report.failures
    key = snapshot_key("wikipedia_squash", hashlib.sha256(moved).hexdigest())
    assert "could not be parsed (NotASeasonPageError" in failure
    assert failure.endswith(f"kept as {key}")
    assert store.get(key) == moved
    assert (report.batch.status, report.batch.staged_count) == (BatchStatus.FAILED, 0)


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_site_that_forbids_us_is_never_asked_for_the_page(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    site = FakeWikipedia(robots="User-agent: AbtalElNile\nDisallow: /\n")

    report = await run(db, plugins, FileDocumentStore(tmp_path), site)

    assert site.requested == ["https://en.wikipedia.org/robots.txt"]
    assert report.failures == (f"{season_url(2025)}: robots.txt does not allow it",)
    assert report.batch.status is BatchStatus.FAILED


# ---------------------------------------------------------------- after the run


@pytest.mark.anyio
@pytest.mark.usefixtures("catalog")
async def test_a_published_adapter_row_keeps_its_page_as_evidence(
    db: Database, plugins: PluginRegistry, tmp_path: Path
) -> None:
    report = await run(db, plugins, FileDocumentStore(tmp_path), FakeWikipedia())
    [row] = [r for r in await staged_rows(db, report.batch.id) if r.athlete.name_en == "Amina Orfi"]
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Amina", family_en="Orfi"), athletes.AthleteGender.WOMEN
    )

    async with unit_of_work(db) as uow:
        await curation.create_athlete_for(uow, row.id, new, CURATOR)
    async with unit_of_work(db) as uow:
        await curation.verify(uow, row.id, EDITOR)  # the adapter entered it: one editor suffices
    [outcome] = await curation.publish(db, plugins, [row.id], EDITOR)

    assert outcome.result_id is not None
    async with unit_of_work(db) as uow:
        result = await competitions.get_result(uow, outcome.result_id)
        linked = await athletes.athlete_by_external_id(uow, "enwiki", "Amina_Orfi")
    assert result is not None
    assert result.source_document_id == row.source_document_id
    assert linked is not None  # the next run matches her straight away


# ---------------------------------------------------------------- the command


@pytest.fixture
def seeded(postgres_url: str, plugins: PluginRegistry) -> str:
    """A synced catalog for tests that run the command itself (it starts its own event loop)."""

    async def sync() -> None:
        database = Database(postgres_url)
        try:
            async with database.engine.begin() as connection:
                tables = await connection.scalars(
                    text(
                        "SELECT tablename FROM pg_tables"
                        " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
                    )
                )
                await connection.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))
            async with unit_of_work(database) as uow:
                await competitions.sync_catalog(uow, plugins)
        finally:
            await database.dispose()

    asyncio.run(sync())
    return postgres_url


def test_the_adapter_command_exits_0_then_1_when_a_page_fails(
    seeded: str, plugins: PluginRegistry, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _seconds: None)  # the polite waits, skipped
    settings = Settings(
        database_url=seeded,
        adapter_contact="https://example.org/contact",
        document_store_dir=tmp_path,
    )
    transport = httpx2.MockTransport(FakeWikipedia())

    first = adapter_runner.run(
        "wikipedia_squash",
        plugins,
        settings,
        since=SEASON_2025[0],
        until=SEASON_2025[1],
        transport=transport,
    )
    second = adapter_runner.run(
        "wikipedia_squash",
        plugins,
        settings,
        since=SEASON_2025[0],
        until=date(2026, 12, 10),
        transport=transport,
    )

    assert (first, second) == (adapter_runner.EXIT_OK, adapter_runner.EXIT_FAILED)
    assert (tmp_path / f"{snapshot_key('wikipedia_squash', DIGEST)}.gz").exists()
