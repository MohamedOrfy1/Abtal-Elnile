"""The outbox relay (ADR-005): publishes unsent outbox rows to RabbitMQ, then marks them sent.

One relay is active at a time: it holds a Postgres advisory lock, and any other copy (for example
during a rolling update) waits on standby. Each batch is one transaction: rows are locked with
``FOR UPDATE SKIP LOCKED``, published with broker confirms, and marked sent. If publishing fails,
the transaction rolls back and the rows go out on a later batch, so delivery is at-least-once and
consumers deduplicate through the inbox.
"""

import asyncio
import contextlib
import time
from collections.abc import Iterable

import structlog
from opentelemetry import metrics, propagate, trace
from opentelemetry.metrics import CallbackOptions, Observation
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection

from abtal.platform.db import Database
from abtal.platform.outbox import EventPublisher, envelope_from_row, outbox

RELAY_LOCK_KEY = 0x0A87A1  # pg advisory lock held by the active relay; any unique bigint
STANDBY_RETRY_S = 5.0
ERROR_BACKOFF_S = 5.0

logger = structlog.get_logger(__name__)


class OutboxRelay:
    def __init__(
        self,
        database: Database,
        publisher: EventPublisher,
        *,
        batch_size: int = 100,
        poll_interval_s: float = 0.5,
        tracer_provider: trace.TracerProvider | None = None,
        meter_provider: metrics.MeterProvider | None = None,
    ) -> None:
        self._db = database
        self._publisher = publisher
        self._batch_size = batch_size
        self._poll_interval_s = poll_interval_s
        self._tracer = trace.get_tracer(__name__, tracer_provider=tracer_provider)
        meter = metrics.get_meter(__name__, meter_provider=meter_provider)
        self._published = meter.create_counter(
            "abtal.outbox.published", unit="{event}", description="Events relayed to RabbitMQ"
        )
        # Alert threshold in the infra plan: oldest unsent row older than 2 minutes.
        meter.create_observable_gauge(
            "abtal.outbox.oldest_unsent_age",
            callbacks=[self._observe_lag],
            unit="s",
            description="Age of the oldest event not yet relayed",
        )
        self.oldest_unsent_age_s = 0.0

    async def relay_batch(self) -> int:
        """Publish up to one batch of unsent events, oldest first; returns how many."""
        async with self._db.engine.begin() as connection:
            rows = (
                (
                    await connection.execute(
                        select(outbox)
                        .where(outbox.c.sent_at.is_(None))
                        .order_by(outbox.c.id)
                        .limit(self._batch_size)
                        .with_for_update(skip_locked=True)
                    )
                )
                .mappings()
                .all()
            )
            for row in rows:
                event = envelope_from_row(row)
                parent = propagate.extract(event.trace_context)
                with self._tracer.start_as_current_span(
                    f"{event.event_type} publish",
                    context=parent,
                    kind=trace.SpanKind.PRODUCER,
                    attributes={
                        "messaging.system": "rabbitmq",
                        "messaging.operation.type": "send",
                        "messaging.destination.name": "abtal.events",
                        "messaging.message.id": str(event.event_id),
                    },
                ):
                    await self._publisher.publish(event)
            if rows:
                await connection.execute(
                    update(outbox)
                    .where(outbox.c.id.in_([row["id"] for row in rows]))
                    .values(sent_at=func.now())
                )
            self.oldest_unsent_age_s = await self._oldest_unsent_age(connection)
        if rows:
            self._published.add(len(rows))
        return len(rows)

    async def run(self, stop: asyncio.Event) -> None:
        """Relay until ``stop`` is set: take the lock or wait on standby, then poll."""
        standby_logged = False
        while not stop.is_set():
            try:
                async with self._db.engine.connect() as lock_connection:
                    if not await _try_lock(lock_connection):
                        if not standby_logged:
                            logger.info("relay.standby", reason="another relay holds the lock")
                            standby_logged = True
                        await _sleep_unless_stopped(stop, STANDBY_RETRY_S)
                        continue
                    standby_logged = False
                    logger.info("relay.active")
                    try:
                        await self._poll(stop)
                    finally:
                        await _unlock(lock_connection)
            except Exception:
                logger.exception("relay.failed", retry_in_s=ERROR_BACKOFF_S)
                await _sleep_unless_stopped(stop, ERROR_BACKOFF_S)
        logger.info("relay.stopped")

    async def _poll(self, stop: asyncio.Event) -> None:
        while not stop.is_set():
            if await self.relay_batch() < self._batch_size:
                await _sleep_unless_stopped(stop, self._poll_interval_s)

    @staticmethod
    async def _oldest_unsent_age(connection: AsyncConnection) -> float:
        oldest = await connection.scalar(
            select(func.min(outbox.c.created_at)).where(outbox.c.sent_at.is_(None))
        )
        return 0.0 if oldest is None else max(0.0, time.time() - oldest.timestamp())

    def _observe_lag(self, _options: CallbackOptions) -> Iterable[Observation]:
        yield Observation(self.oldest_unsent_age_s)


async def _try_lock(connection: AsyncConnection) -> bool:
    acquired = bool(await connection.scalar(select(func.pg_try_advisory_lock(RELAY_LOCK_KEY))))
    # The lock belongs to the session, not the transaction: end the transaction so this
    # connection does not sit idle in one (which would hold back vacuum) while the relay runs.
    await connection.commit()
    return acquired


async def _unlock(connection: AsyncConnection) -> None:
    # The pool keeps the connection (and a session-level lock) alive, so release it explicitly.
    with contextlib.suppress(Exception):
        await connection.scalar(select(func.pg_advisory_unlock(RELAY_LOCK_KEY)))
        await connection.commit()


async def _sleep_unless_stopped(stop: asyncio.Event, seconds: float) -> None:
    with contextlib.suppress(TimeoutError):
        await asyncio.wait_for(stop.wait(), seconds)
