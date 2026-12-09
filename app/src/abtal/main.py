"""Command line for the one image and its three run modes (ADR-001, infra plan).

- ``abtal api [--reload]``: public and curation API, web pages.
- ``abtal worker``: event consumers and outbox relay, with health endpoints.
- ``abtal adapter <source>``: one run of a source plug-in, for its Kubernetes CronJob.
"""

import argparse
from collections.abc import Sequence
from pathlib import Path

import uvicorn
from fastapi import FastAPI

import abtal
from abtal import adapter_runner, app, workers
from abtal.platform.logging import configure_logging
from abtal.platform.settings import Settings
from abtal.platform.telemetry import create_telemetry, install_globally


def api_app() -> FastAPI:
    """uvicorn factory for ``abtal api``; runs in the serving process, including under --reload."""
    settings = Settings()
    configure_logging(settings)
    telemetry = create_telemetry(settings, app.SERVICE_NAME)
    install_globally(telemetry)
    return app.create_app(settings, telemetry)


def worker_app() -> FastAPI:
    """uvicorn factory for ``abtal worker``."""
    settings = Settings()
    configure_logging(settings)
    telemetry = create_telemetry(settings, workers.SERVICE_NAME)
    install_globally(telemetry)
    return workers.create_worker_app(settings, telemetry)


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


def _run_adapter(settings: Settings, source: str) -> int:
    telemetry = create_telemetry(settings, adapter_runner.SERVICE_NAME)
    install_globally(telemetry)
    try:
        return adapter_runner.run(source, telemetry.tracer_provider)
    finally:
        telemetry.shutdown()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="abtal", description="Abtal El Nile")
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    api = commands.add_parser("api", help="serve the public and curation API")
    worker = commands.add_parser("worker", help="run event consumers and the outbox relay")
    for server in (api, worker):
        server.add_argument("--host", help="listen address (default: ABTAL_HTTP_HOST)")
        server.add_argument("--port", type=int, help="listen port (default: ABTAL_HTTP_PORT)")
    api.add_argument("--reload", action="store_true", help="restart on code changes (local)")

    adapter = commands.add_parser("adapter", help="run one source adapter once")
    adapter.add_argument("source", help="source plug-in key, e.g. squashinfo")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    settings = Settings()
    configure_logging(settings)

    match args.command:
        case "api":
            _serve("abtal.main:api_app", settings, args)
        case "worker":
            _serve("abtal.main:worker_app", settings, args)
        case "adapter":
            return _run_adapter(settings, args.source)
    return 0
