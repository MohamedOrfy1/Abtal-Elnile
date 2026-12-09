"""``abtal relay``: publishes the outbox to RabbitMQ (ADR-005)."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from faststream.rabbit import RabbitBroker

from abtal.platform import messaging
from abtal.platform.db import Database
from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.relay import OutboxRelay
from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry, create_telemetry

SERVICE_NAME = "abtal-relay"


def create_relay_app(
    settings: Settings | None = None,
    telemetry: Telemetry | None = None,
    *,
    database: Database | None = None,
    broker: RabbitBroker | None = None,
) -> FastAPI:
    settings = settings or Settings()
    telemetry = telemetry or create_telemetry(settings, SERVICE_NAME)
    db = database or Database.from_settings(settings)
    mq = broker or messaging.create_broker(settings.rabbitmq_url.get_secret_value())
    relay = OutboxRelay(
        db,
        messaging.RabbitEventPublisher(mq),
        batch_size=settings.relay_batch_size,
        poll_interval_s=settings.relay_poll_interval_s,
        tracer_provider=telemetry.tracer_provider,
        meter_provider=telemetry.meter_provider,
    )

    checks = HealthChecks()
    checks.add("postgres", db.ping)
    checks.add("rabbitmq", lambda: messaging.check_ready(mq))

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        await mq.connect()
        await mq.declare_exchange(messaging.EVENTS_EXCHANGE)
        stop = asyncio.Event()
        task = asyncio.create_task(relay.run(stop), name="outbox-relay")
        try:
            yield
        finally:
            stop.set()
            await task
            await mq.stop()
            await db.dispose()

    return create_http_app(
        title="Abtal El Nile relay", telemetry=telemetry, health_checks=checks, lifespan=lifespan
    )
