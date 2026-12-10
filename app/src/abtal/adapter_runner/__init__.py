"""Runs one source plug-in politely and stages what it fetches (ADR-007).

Each source gets a Kubernetes CronJob running ``abtal adapter <source>``. Sources come from the
plug-in registry. Fetching through the polite client and staging what a source parses arrive with
the curation module, so for now a known source is reported as not runnable yet. Both cases exit
non-zero, so a misconfigured or premature job fails loudly instead of doing nothing quietly.
"""

import structlog
from opentelemetry import trace
from opentelemetry.trace import TracerProvider

from abtal.sports.registry import PluginRegistry

SERVICE_NAME = "abtal-adapter"
EXIT_UNKNOWN_SOURCE = 2
EXIT_RUNNER_NOT_BUILT = 3

logger = structlog.get_logger(__name__)


def run(source: str, plugins: PluginRegistry, tracer_provider: TracerProvider | None = None) -> int:
    """One adapter run for ``source``, traced as one span; returns the process exit code."""
    tracer = trace.get_tracer(__name__, tracer_provider=tracer_provider)
    with tracer.start_as_current_span("adapter.run", attributes={"abtal.source": source}):
        if source not in plugins.sources:
            logger.error(
                "adapter.unknown_source", source=source, known_sources=sorted(plugins.sources)
            )
            return EXIT_UNKNOWN_SOURCE
        logger.error(
            "adapter.runner_not_built", source=source, sport=plugins.source(source).sport_key
        )
        return EXIT_RUNNER_NOT_BUILT
