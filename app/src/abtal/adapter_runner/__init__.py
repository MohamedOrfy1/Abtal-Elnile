"""Runs one source plug-in politely and stages what it fetches (ADR-007).

Each source gets a Kubernetes CronJob running ``abtal adapter <source>``. Source plug-ins are
discovered through entry points once the sports kernel exists (build step 5); until then no
source is known, and the runner says so and exits non-zero so a misconfigured job fails loudly.
"""

import structlog
from opentelemetry import trace
from opentelemetry.trace import TracerProvider

SERVICE_NAME = "abtal-adapter"
EXIT_UNKNOWN_SOURCE = 2

logger = structlog.get_logger(__name__)


def known_sources() -> list[str]:
    return []


def run(source: str, tracer_provider: TracerProvider | None = None) -> int:
    """One adapter run for ``source``, traced as one span; returns the process exit code."""
    tracer = trace.get_tracer(__name__, tracer_provider=tracer_provider)
    with tracer.start_as_current_span("adapter.run", attributes={"abtal.source": source}):
        if source not in known_sources():
            logger.error("adapter.unknown_source", source=source, known_sources=known_sources())
            return EXIT_UNKNOWN_SOURCE
        return 0
