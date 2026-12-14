"""Runs one source plug-in politely and stages what it fetches (ADR-007).

Each source gets a Kubernetes CronJob running ``abtal adapter <source>``. One run:

1. ``plan`` lists the pages holding results for the window (``--since``/``--until``; by default
   the past year up to today). Parsing a page may ask for more pages it links to (a list's event
   pages); those are followed too, on the same site only, each URL once, up to
   ``MAX_FOLLOWED`` per run.
2. Each page is fetched through the polite client (robots.txt, the source's rate limit, retries),
   kept unchanged in the document store as provenance, then parsed by the plug-in.
3. Everything parsed is staged as one ingestion batch, in one transaction, for curators to review.
   Nothing is published here.

A page that can't be fetched or parsed doesn't stop the others: the run stages what it got and
exits 1, so the CronJob shows the failure (two in a row raise an alert). A page's stored copy is
kept even when parsing fails, so the parser can be fixed against the exact bytes.
"""

import asyncio
from collections import deque
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urlsplit

import httpx2
import structlog
from opentelemetry import trace
from opentelemetry.trace import Tracer, TracerProvider

from abtal.adapter_runner.polite_client import (
    FetchError,
    FetchPolicy,
    PoliteHttpClient,
    user_agent,
)
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import Batch, FetchedPage, SourceRun
from abtal.platform.db import Database
from abtal.platform.documents import DocumentStore, FileDocumentStore, content_hash, snapshot_key
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import FetchTask, PoliteClient, SourcePlugin
from abtal.sports.registry import PluginRegistry

SERVICE_NAME = "abtal-adapter"
EXIT_OK = 0
EXIT_FAILED = 1  # some pages failed, or staging did: see the logs and the batch
EXIT_UNKNOWN_SOURCE = 2
EXIT_NOT_CONFIGURED = 3  # no contact for the User-Agent, or a window that ends before it starts
MAX_FOLLOWED = 500  # links followed per run: a year of UIPM events is about 100 pages

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class RunReport:
    source: str
    since: date
    until: date
    pages: int  # fetched, stored and parsed
    failures: tuple[str, ...]  # "<url>: <why>", for pages that weren't
    batch: Batch


def run(
    source: str,
    plugins: PluginRegistry,
    settings: Settings,
    *,
    since: date | None = None,
    until: date | None = None,
    tracer_provider: TracerProvider | None = None,
    transport: httpx2.BaseTransport | None = None,
) -> int:
    """One adapter run for ``source``, traced as one span; returns the process exit code."""
    tracer = trace.get_tracer(__name__, tracer_provider=tracer_provider)
    with tracer.start_as_current_span("adapter.run", attributes={"abtal.source": source}):
        if source not in plugins.sources:
            logger.error(
                "adapter.unknown_source", source=source, known_sources=sorted(plugins.sources)
            )
            return EXIT_UNKNOWN_SOURCE
        if not settings.adapter_contact:
            logger.error(
                "adapter.no_contact",
                source=source,
                hint="set ABTAL_ADAPTER_CONTACT to an email address or web page: sites ask "
                "automated clients to say how to reach whoever runs them",
            )
            return EXIT_NOT_CONFIGURED
        until = until or datetime.now(UTC).date()
        since = since or until - timedelta(days=settings.adapter_window_days)
        if since > until:
            logger.error("adapter.bad_window", since=since.isoformat(), until=until.isoformat())
            return EXIT_NOT_CONFIGURED
        plugin = plugins.source(source)
        policy = FetchPolicy(
            user_agent=user_agent(settings.adapter_contact),
            rate_limit=plugin.rate_limit,
            timeout_s=settings.adapter_timeout_s,
            max_attempts=settings.adapter_max_attempts,
            max_bytes=settings.adapter_max_page_bytes,
        )
        try:
            with PoliteHttpClient(policy, transport=transport) as client:
                report = asyncio.run(
                    _run_with_database(
                        settings,
                        plugins,
                        plugin,
                        client=client,
                        store=FileDocumentStore(settings.document_store_dir),
                        since=since,
                        until=until,
                        tracer=tracer,
                    )
                )
        except Exception:  # staging failed: nothing was staged, and the job must say so
            logger.exception("adapter.failed", source=source)
            return EXIT_FAILED
        return EXIT_FAILED if report.failures else EXIT_OK


async def _run_with_database(
    settings: Settings,
    plugins: PluginRegistry,
    plugin: SourcePlugin,
    *,
    client: PoliteClient,
    store: DocumentStore,
    since: date,
    until: date,
    tracer: Tracer,
) -> RunReport:
    database = Database.from_settings(settings)
    try:
        return await run_source(
            plugin,
            plugins,
            database,
            client=client,
            store=store,
            since=since,
            until=until,
            tracer=tracer,
        )
    finally:
        await database.dispose()


async def run_source(
    plugin: SourcePlugin,
    plugins: PluginRegistry,
    database: Database,
    *,
    client: PoliteClient,
    store: DocumentStore,
    since: date,
    until: date,
    tracer: Tracer | None = None,
) -> RunReport:
    """Fetch, keep and parse the planned pages, then stage what they held as one batch."""
    tracer = tracer or trace.get_tracer(__name__)
    logger.info(
        "adapter.started", source=plugin.key, since=since.isoformat(), until=until.isoformat()
    )
    pages, failures = await asyncio.to_thread(
        lambda: collect_pages(plugin, client, store, since=since, until=until, tracer=tracer)
    )
    async with unit_of_work(database) as uow:
        batch = await curation.stage_source_run(
            uow, plugins, SourceRun(plugin.key, tuple(pages), tuple(failures))
        )
    report = RunReport(plugin.key, since, until, len(pages), tuple(failures), batch)
    logger.info(
        "adapter.completed",
        source=plugin.key,
        pages=report.pages,
        failures=len(report.failures),
        batch_id=str(batch.id),
        staged=batch.staged_count,
        duplicates=batch.duplicate_count,
        invalid=batch.invalid_count,
    )
    return report


def collect_pages(
    plugin: SourcePlugin,
    client: PoliteClient,
    store: DocumentStore,
    *,
    since: date,
    until: date,
    tracer: Tracer,
) -> tuple[list[FetchedPage], list[str]]:
    """The planned pages, each fetched, stored and parsed; and why the others weren't. Runs in a
    worker thread: the client waits between requests, as politeness asks."""
    pages: list[FetchedPage] = []
    failures: list[str] = []
    queue = deque(plugin.plan(since, until))
    seen = {task.url for task in queue}
    followed = 0
    while queue:
        task = queue.popleft()
        with tracer.start_as_current_span("adapter.page", attributes={"url.full": task.url}):
            outcome = _collect(plugin, client, store, task)
        if isinstance(outcome, str):
            failures.append(outcome)
            continue
        page, links = outcome
        pages.append(page)
        for link in links:
            if link.url in seen:
                continue
            seen.add(link.url)
            if not _same_site(link.url, page.url):
                logger.warning(
                    "adapter.link_off_site", source=plugin.key, url=link.url, page=page.url
                )
                continue
            if followed >= MAX_FOLLOWED:
                failures.append(f"{link.url}: not followed, the run reached {MAX_FOLLOWED} links")
                continue
            followed += 1
            queue.append(link)
    return pages, failures


def _same_site(url: str, page_url: str) -> bool:
    link, page = urlsplit(url), urlsplit(page_url)
    return link.scheme == "https" and (link.hostname, link.port) == (page.hostname, page.port)


def _collect(
    plugin: SourcePlugin, client: PoliteClient, store: DocumentStore, task: FetchTask
) -> tuple[FetchedPage, list[FetchTask]] | str:
    """The page and the links it asks to follow, or why there is none (``"<url>: <why>"``)."""
    url = task.url
    try:
        doc = plugin.fetch(task, client)
    except FetchError as exc:
        logger.warning("adapter.page_not_fetched", source=plugin.key, url=url, reason=exc.reason)
        return f"{url}: {exc.reason}"
    except Exception as exc:  # a plug-in bug must not stop the other pages
        logger.exception("adapter.fetch_crashed", source=plugin.key, url=url)
        return f"{url}: the plug-in's fetch failed ({type(exc).__name__})"
    digest = content_hash(doc.body)
    key = snapshot_key(plugin.key, digest)
    store.put(key, doc.body)
    try:
        parsed = list(plugin.parse(doc))
    except Exception as exc:  # a layout change or a parser bug: report it, keep the page
        logger.exception("adapter.parse_failed", source=plugin.key, url=url, snapshot=key)
        return f"{url}: could not be parsed ({type(exc).__name__}: {exc}); kept as {key}"
    links = [item for item in parsed if isinstance(item, FetchTask)]
    items = tuple(item for item in parsed if not isinstance(item, FetchTask))
    logger.info(
        "adapter.page_parsed",
        source=plugin.key,
        url=url,
        items=len(items),
        links=len(links),
        snapshot=key,
    )
    return FetchedPage(doc.url, doc.fetched_at, digest, key, items), links
