"""The worker process: event consumers, and the outbox relay (ADR-005, build step 4).

It serves the shared health endpoints on its own port so Kubernetes can probe it; its background
tasks will start and stop with the HTTP app's lifespan, so SIGTERM drains them cleanly.
"""

from fastapi import FastAPI

from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry

SERVICE_NAME = "abtal-worker"


def create_worker_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    health_checks: HealthChecks | None = None,
) -> FastAPI:
    settings = settings or Settings()
    return create_http_app(
        title="Abtal El Nile worker",
        telemetry=telemetry or create_telemetry(settings, SERVICE_NAME),
        health_checks=health_checks or HealthChecks(),
    )
