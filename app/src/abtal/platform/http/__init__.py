"""The HTTP base every process serves: health probes, problem details, tracing and access logs.

``abtal api`` builds the full application on top of it; ``abtal worker`` serves just this, so its
pods have the same probes (infra plan: every app pod has liveness and readiness probes).
"""

from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import structlog
from fastapi import FastAPI
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor

from abtal import __version__
from abtal.platform.http import health
from abtal.platform.http.health import HealthChecks
from abtal.platform.http.middleware import RequestContextMiddleware
from abtal.platform.http.problems import install_problem_handlers
from abtal.platform.telemetry import Telemetry

__all__ = ["HealthChecks", "create_http_app"]

logger = structlog.get_logger(__name__)

Lifespan = Callable[[FastAPI], AbstractAsyncContextManager[None]]


@asynccontextmanager
async def _no_lifespan(_app: FastAPI) -> AsyncIterator[None]:
    yield


def create_http_app(
    *,
    title: str,
    telemetry: Telemetry,
    health_checks: HealthChecks,
    lifespan: Lifespan = _no_lifespan,
) -> FastAPI:
    @asynccontextmanager
    async def run(app: FastAPI) -> AsyncIterator[None]:
        logger.info("process.started", title=title, version=__version__)
        try:
            async with lifespan(app):
                yield
        finally:
            logger.info("process.stopping", title=title)
            telemetry.shutdown()  # flushes spans and metrics still buffered

    app = FastAPI(title=title, version=__version__, lifespan=run)
    app.include_router(health.health_router(health_checks))
    app.add_middleware(RequestContextMiddleware, quiet_paths=health.PATHS)
    install_problem_handlers(app)
    # Wraps the whole middleware stack, so everything above runs inside the request span.
    # Probes are not traced: they would be most of the spans and tell us nothing.
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=telemetry.tracer_provider,
        meter_provider=telemetry.meter_provider,
        excluded_urls=",".join(health.PATHS),
    )
    return app
