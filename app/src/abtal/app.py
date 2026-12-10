"""The API process: public API (``/v1``), curation API (``/curation/v1``) and the HTMX pages.

Module routers are mounted here as the modules arrive (build step 7 onwards). Readiness checks
only Postgres: public reads come from Postgres read models and keep working while RabbitMQ or the
workers are down (architecture: "Write path").
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from abtal.platform.db import Database
from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry
from abtal.sports.registry import PluginRegistry, load_registry

SERVICE_NAME = "abtal-api"


def create_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    *,
    database: Database | None = None,
    plugins: PluginRegistry | None = None,
) -> FastAPI:
    settings = settings or Settings()
    db = database or Database.from_settings(settings)
    registry = plugins if plugins is not None else load_registry()
    checks = HealthChecks()
    checks.add("postgres", db.ping)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.database = db
        app.state.plugins = registry
        try:
            yield
        finally:
            await db.dispose()

    return create_http_app(
        title="Abtal El Nile API",
        telemetry=telemetry or create_telemetry(settings, SERVICE_NAME),
        health_checks=checks,
        lifespan=lifespan,
    )
