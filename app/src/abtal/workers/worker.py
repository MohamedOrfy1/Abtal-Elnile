"""``abtal worker``: runs every module's event consumers."""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from faststream.rabbit import RabbitBroker

from abtal.modules.curation.api.consumers import CsvImportConsumer
from abtal.modules.rankings.api.consumers import RankingsConsumer, RecordsConsumer
from abtal.modules.search import service as search
from abtal.modules.search.api.consumers import SearchConsumer
from abtal.platform import messaging
from abtal.platform.consumers import EventConsumer, RetryPolicy, declare_topology, subscribe
from abtal.platform.db import Database
from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry
from abtal.sports.registry import PluginRegistry, load_registry

SERVICE_NAME = "abtal-worker"

logger = structlog.get_logger(__name__)


def registered_consumers(plugins: PluginRegistry, meili: search.MeiliClient) -> list[EventConsumer]:
    """Every module's consumers. Cache purge joins with production (step 16)."""
    return [
        CsvImportConsumer(plugins),
        RankingsConsumer(plugins),
        RecordsConsumer(plugins),
        SearchConsumer(meili),
    ]


def create_worker_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    *,
    database: Database | None = None,
    broker: RabbitBroker | None = None,
    consumers: Sequence[EventConsumer] | None = None,
    plugins: PluginRegistry | None = None,
    meili: search.MeiliClient | None = None,
) -> FastAPI:
    settings = settings or Settings()
    telemetry = telemetry or create_telemetry(settings, SERVICE_NAME)
    db = database or Database.from_settings(settings)
    registry = plugins if plugins is not None else load_registry()
    mq = broker or messaging.create_broker(settings.rabbitmq_url.get_secret_value())
    index = meili or search.MeiliClient.connect(
        settings.meili_url, settings.meili_api_key.get_secret_value()
    )
    active = list(registered_consumers(registry, index) if consumers is None else consumers)
    policy = RetryPolicy(settings.consumer_max_attempts, settings.consumer_retry_delay_s)
    for consumer in active:
        subscribe(mq, consumer, db, policy, tracer_provider=telemetry.tracer_provider)

    checks = HealthChecks()
    checks.add("postgres", db.ping)
    checks.add("rabbitmq", lambda: messaging.check_ready(mq))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        app.state.plugins = registry  # consumers rank and validate through sport plug-ins
        try:
            await search.ensure_ready(index)
        except search.SearchUnavailableError as exc:
            # Not fatal: the search consumer's events wait in RabbitMQ and retry until it's back.
            logger.warning("worker.search_unavailable", error=str(exc))
        await mq.connect()
        await declare_topology(mq, active, policy)
        await mq.start()
        logger.info("worker.consuming", consumers=[consumer.name for consumer in active])
        try:
            yield
        finally:
            await mq.stop()
            await index.close()
            await db.dispose()

    return create_http_app(
        title="Abtal El Nile worker", telemetry=telemetry, health_checks=checks, lifespan=lifespan
    )
