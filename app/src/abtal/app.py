"""The API process: public API (``/v1``), curation API (``/curation/v1``) and the HTMX pages.

Module routers are mounted here as the modules arrive (build step 7 onwards).
"""

from fastapi import FastAPI

from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry

SERVICE_NAME = "abtal-api"


def create_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    health_checks: HealthChecks | None = None,
) -> FastAPI:
    settings = settings or Settings()
    return create_http_app(
        title="Abtal El Nile API",
        telemetry=telemetry or create_telemetry(settings, SERVICE_NAME),
        health_checks=health_checks or HealthChecks(),
    )
