"""Command line for the one image and its five run modes, one per workload (ADR-001, infra plan).

- ``abtal api [--reload]``: public and curation API, web pages.
- ``abtal worker``: event consumers.
- ``abtal relay``: the outbox relay, one active at a time.
- ``abtal adapter <source> [--since DATE] [--until DATE]``: one run of a source plug-in, for its
  Kubernetes CronJob.
- ``abtal migrate``: Alembic upgrade to head, then the sport catalog from the plug-ins, as an
  Argo CD PreSync Job.
- ``abtal reindex``: rebuild the search index from Postgres (after a restore, or when the
  indexed document changes shape).

``api``, ``worker`` and ``relay`` serve ``/health/live`` and ``/health/ready`` for their probes.
Every mode loads the plug-in registry first and refuses to start if a plug-in
fails its checks (ADR-001). In production, every mode also refuses to start (exit 4) while a
secret is still at its local default: its Sealed Secret is missing or misnamed.
"""

import argparse
import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import structlog
import uvicorn
from fastapi import FastAPI

import abtal
from abtal import adapter_runner, app, migrations, workers
from abtal.modules.competitions import service as competitions
from abtal.modules.competitions.domain import CatalogCounts
from abtal.modules.search import service as search
from abtal.platform import db
from abtal.platform.logging import configure_logging
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry, install_globally
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginLoadError, PluginRegistry, load_registry
from abtal.workers import relay, worker

logger = structlog.get_logger(__name__)

EXIT_UNSAFE_SETTINGS = 4


@dataclass(frozen=True)
class _Process:
    settings: Settings
    telemetry: Telemetry
    database: db.Database
    plugins: PluginRegistry


def _plugins() -> PluginRegistry:
    """The plug-in registry, or exit 1 after logging every problem (a broken deploy stops here)."""
    try:
        return load_registry()
    except PluginLoadError as exc:
        logger.error("plugins.invalid", problems=list(exc.problems))
        raise SystemExit(1) from exc


def _bootstrap(service_name: str) -> _Process:
    """Per-process setup for a served run mode: logging, telemetry, plug-ins, the database."""
    settings = Settings()
    configure_logging(settings)
    telemetry = create_telemetry(settings, service_name)
    install_globally(telemetry)
    plugins = _plugins()
    database = db.Database.from_settings(settings)
    db.instrument(database, telemetry)
    return _Process(settings, telemetry, database, plugins)


# uvicorn factories: they run in the serving process, including under --reload.


def api_app() -> FastAPI:
    p = _bootstrap(app.SERVICE_NAME)
    return app.create_app(p.settings, p.telemetry, database=p.database, plugins=p.plugins)


def worker_app() -> FastAPI:
    p = _bootstrap(worker.SERVICE_NAME)
    return workers.create_worker_app(
        p.settings, p.telemetry, database=p.database, plugins=p.plugins
    )


def relay_app() -> FastAPI:
    p = _bootstrap(relay.SERVICE_NAME)
    return workers.create_relay_app(p.settings, p.telemetry, database=p.database)


def _serve(factory: str, settings: Settings, args: argparse.Namespace) -> None:
    reload: bool = getattr(args, "reload", False)
    uvicorn.run(
        factory,
        factory=True,
        host=args.host or settings.http_host,
        port=args.port or settings.http_port,
        reload=reload,
        reload_dirs=[str(Path(abtal.__file__).parent)] if reload else None,
        log_config=None,  # keep our logging; uvicorn's records flow through it
        log_level=settings.log_level.lower(),
        access_log=False,  # RequestContextMiddleware logs requests, with their trace IDs
        server_header=False,
    )


def _run_adapter(settings: Settings, args: argparse.Namespace) -> int:
    telemetry = create_telemetry(settings, adapter_runner.SERVICE_NAME)
    install_globally(telemetry)
    try:
        return adapter_runner.run(
            args.source,
            _plugins(),
            settings,
            since=args.since,
            until=args.until,
            tracer_provider=telemetry.tracer_provider,
        )
    finally:
        telemetry.shutdown()


def _migrate(settings: Settings) -> int:
    """Upgrade the schema, then mirror the installed sport plug-ins into the catalog tables. Runs
    once per deploy, before the new version starts, so every pod finds the catalog it expects."""
    logger.info("migrate.started")
    plugins = _plugins()
    try:
        migrations.upgrade(settings.database_url.get_secret_value())
        counts = asyncio.run(_sync_catalog(settings, plugins))
    except Exception:
        logger.exception("migrate.failed")
        return 1
    logger.info(
        "migrate.completed",
        sports=counts.sports,
        disciplines=counts.disciplines,
        categories=counts.categories,
    )
    return 0


async def _sync_catalog(settings: Settings, plugins: PluginRegistry) -> CatalogCounts:
    database = db.Database.from_settings(settings)
    try:
        async with unit_of_work(database) as uow:
            return await competitions.sync_catalog(uow, plugins)
    finally:
        await database.dispose()


def _reindex(settings: Settings) -> int:
    logger.info("reindex.started")
    try:
        count = asyncio.run(_reindex_all(settings))
    except search.SearchUnavailableError as exc:
        logger.error("reindex.failed", error=str(exc))
        return 1
    logger.info("reindex.completed", athletes=count)
    return 0


async def _reindex_all(settings: Settings) -> int:
    database = db.Database.from_settings(settings)
    meili = search.MeiliClient.connect(
        settings.meili_url, settings.meili_api_key.get_secret_value()
    )
    try:
        async with unit_of_work(database) as uow:
            return await search.reindex_all(uow, meili)
    finally:
        await meili.close()
        await database.dispose()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="abtal", description="Abtal El Nile")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    api = commands.add_parser("api", help="serve the public and curation API")
    worker_cmd = commands.add_parser("worker", help="run the event consumers")
    relay_cmd = commands.add_parser("relay", help="relay the outbox to RabbitMQ")
    for server in (api, worker_cmd, relay_cmd):
        server.add_argument("--host", help="listen address (default: ABTAL_HTTP_HOST)")
        server.add_argument("--port", type=int, help="listen port (default: ABTAL_HTTP_PORT)")
    api.add_argument("--reload", action="store_true", help="restart on code changes (local)")

    adapter = commands.add_parser("adapter", help="run one source adapter once")
    adapter.add_argument("source", help="source plug-in key, e.g. wikipedia_squash")
    adapter.add_argument(
        "--since",
        type=date.fromisoformat,
        help="first day of results to fetch, e.g. 2025-08-01 (default: a year before --until)",
    )
    adapter.add_argument(
        "--until", type=date.fromisoformat, help="last day of results to fetch (default: today)"
    )

    commands.add_parser("migrate", help="upgrade the database schema to the latest revision")
    commands.add_parser("reindex", help="rebuild the search index from Postgres")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings)
    if unsafe := settings.unsafe_for_production():
        # Names only: the values are secrets. A missing Sealed Secret stops the deploy here.
        logger.error("settings.local_defaults_in_production", settings=unsafe)
        return EXIT_UNSAFE_SETTINGS

    match args.command:
        case "api":
            _serve("abtal.main:api_app", settings, args)
        case "worker":
            _serve("abtal.main:worker_app", settings, args)
        case "relay":
            _serve("abtal.main:relay_app", settings, args)
        case "adapter":
            return _run_adapter(settings, args)
        case "migrate":
            return _migrate(settings)
        case "reindex":
            return _reindex(settings)
    return 0
