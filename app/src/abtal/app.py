"""The API process: public API (``/v1``), curation API (``/curation/v1``) and the HTMX pages.

Module routers are mounted here as the modules get HTTP routes (curation from build step 8), and
the curator console's pages under ``/console`` (build step 12).
Readiness checks only Postgres: public reads come from Postgres read models and keep working while
RabbitMQ or the workers are down (architecture: "Write path"). Keycloak and Redis are not
readiness checks either: keys are cached, public pages need no sign-in, and only the console's
sessions live in Redis.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx2
from fastapi import FastAPI

from abtal.modules.curation import api as curation_api
from abtal.modules.public_api import api as public_api
from abtal.modules.search import service as search
from abtal.platform.auth import TokenVerifier
from abtal.platform.db import Database
from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.oidc import OidcClient
from abtal.platform.sessions import RedisSessionStore, SessionStore
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry
from abtal.sports.registry import PluginRegistry, load_registry
from abtal.web import install_console

SERVICE_NAME = "abtal-api"


def create_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    *,
    database: Database | None = None,
    plugins: PluginRegistry | None = None,
    token_verifier: TokenVerifier | None = None,
    session_store: SessionStore | None = None,
    oidc: OidcClient | None = None,
    meili: search.MeiliClient | None = None,
) -> FastAPI:
    settings = settings or Settings()
    db = database or Database.from_settings(settings)
    registry = plugins if plugins is not None else load_registry()
    verifier = token_verifier or TokenVerifier.from_jwks(
        issuer=settings.oidc_issuer, audience=settings.oidc_audience, jwks_url=settings.jwks_url
    )
    index = meili or search.MeiliClient.connect(
        settings.meili_url, settings.meili_api_key.get_secret_value()
    )
    sessions = session_store or RedisSessionStore.from_url(settings.redis_url.get_secret_value())
    checks = HealthChecks()
    checks.add("postgres", db.ping)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.settings = settings
        app.state.database = db
        app.state.plugins = registry
        app.state.token_verifier = verifier
        app.state.session_store = sessions
        app.state.meili = index
        async with httpx2.AsyncClient() as http:
            app.state.oidc = oidc or OidcClient(
                issuer=settings.oidc_issuer,
                client_id=settings.oidc_client_id,
                client_secret=settings.oidc_client_secret.get_secret_value(),
                redirect_uri=f"{settings.public_url.rstrip('/')}/console/auth/callback",
                http=http,
            )
            try:
                yield
            finally:
                await sessions.close()
                await index.close()
                await db.dispose()

    app = create_http_app(
        title="Abtal El Nile API",
        telemetry=telemetry or create_telemetry(settings, SERVICE_NAME),
        health_checks=checks,
        lifespan=lifespan,
    )
    app.include_router(public_api.router)
    app.include_router(curation_api.router)
    install_console(app)
    return app
