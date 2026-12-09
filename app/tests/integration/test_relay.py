"""The outbox relay publishes every committed event, in order, once it is confirmed."""

import asyncio
import json
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from faststream.rabbit import RabbitBroker, RabbitQueue
from opentelemetry import trace
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select, update
from tests.integration.helpers import eventually

from abtal.platform.db import Database
from abtal.platform.events import Actor, EventEnvelope, new_event
from abtal.platform.ids import new_id
from abtal.platform.messaging import EVENTS_EXCHANGE, RabbitEventPublisher
from abtal.platform.outbox import outbox
from abtal.platform.relay import OutboxRelay
from abtal.platform.unit_of_work import unit_of_work

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SYSTEM = Actor.system("test")


class RecordingPublisher:
    def __init__(self, fail_on: int | None = None) -> None:
        self.published: list[EventEnvelope] = []
        self.fail_on = fail_on

    async def publish(self, event: EventEnvelope) -> None:
        if self.fail_on is not None and len(self.published) == self.fail_on:
            raise ConnectionError("broker went away")
        self.published.append(event)


async def _record(db: Database, *event_types: str) -> list[EventEnvelope]:
    events = [new_event(event_type, {"n": n}, SYSTEM) for n, event_type in enumerate(event_types)]
    async with unit_of_work(db) as uow:
        for event in events:
            await uow.record_event(event, aggregate_id=new_id())
    return events


async def _unsent_ids(db: Database) -> list[UUID]:
    async with db.engine.connect() as connection:
        rows = await connection.scalars(
            select(outbox.c.id).where(outbox.c.sent_at.is_(None)).order_by(outbox.c.id)
        )
        return list(rows)


async def test_a_batch_publishes_unsent_events_oldest_first_and_marks_them_sent(
    db: Database,
) -> None:
    events = await _record(db, "result.published.v1", "athlete.merged.v1", "result.retracted.v1")
    publisher = RecordingPublisher()
    relay = OutboxRelay(db, publisher, batch_size=2)

    first = await relay.relay_batch()
    second = await relay.relay_batch()
    third = await relay.relay_batch()

    assert (first, second, third) == (2, 1, 0)
    assert [event.event_id for event in publisher.published] == [e.event_id for e in events]
    assert publisher.published == events  # the envelope survives the round trip unchanged
    assert await _unsent_ids(db) == []


async def test_a_failed_publish_leaves_the_whole_batch_unsent_for_the_next_try(
    db: Database,
) -> None:
    events = await _record(db, "result.published.v1", "result.published.v1")
    relay = OutboxRelay(db, RecordingPublisher(fail_on=1))

    with pytest.raises(ConnectionError):
        await relay.relay_batch()

    # The first event may already be at the broker; consumers deduplicate through the inbox.
    assert await _unsent_ids(db) == [event.event_id for event in events]
    retry = RecordingPublisher()
    assert await OutboxRelay(db, retry).relay_batch() == 2


async def test_concurrent_batches_never_publish_the_same_event_twice(db: Database) -> None:
    await _record(db, *["result.published.v1"] * 20)
    publisher = RecordingPublisher()
    relays = [OutboxRelay(db, publisher, batch_size=5) for _ in range(4)]

    counts = await asyncio.gather(*(relay.relay_batch() for relay in relays))

    assert sum(counts) == 20
    assert len({event.event_id for event in publisher.published}) == 20


async def test_only_one_relay_is_active_at_a_time(db: Database) -> None:
    first, second = RecordingPublisher(), RecordingPublisher()
    stop = asyncio.Event()
    active = asyncio.create_task(OutboxRelay(db, first, poll_interval_s=0.05).run(stop))
    await asyncio.sleep(0.3)  # let the first relay take the lock
    standby = asyncio.create_task(OutboxRelay(db, second, poll_interval_s=0.05).run(stop))
    await asyncio.sleep(0.3)

    await _record(db, "result.published.v1", "result.published.v1")
    await eventually(lambda: _unsent_ids(db), until=lambda ids: ids == [])
    stop.set()
    await asyncio.gather(active, standby)

    assert (len(first.published), len(second.published)) == (2, 0)


async def test_lag_gauge_reports_the_age_of_the_oldest_unsent_event(db: Database) -> None:
    reader = InMemoryMetricReader()
    relay = OutboxRelay(
        db,
        RecordingPublisher(),
        batch_size=1,
        meter_provider=MeterProvider(metric_readers=[reader]),
    )
    await _record(db, "result.published.v1", "result.published.v1")
    async with db.engine.begin() as connection:  # make the events look ten minutes old
        await connection.execute(
            update(outbox).values(created_at=outbox.c.created_at - timedelta(minutes=10))
        )

    await relay.relay_batch()  # one of two sent; the other is still waiting
    lag_while_behind = _gauge(reader, "abtal.outbox.oldest_unsent_age")
    await relay.relay_batch()
    lag_when_caught_up = _gauge(reader, "abtal.outbox.oldest_unsent_age")

    assert lag_while_behind >= 600
    assert lag_when_caught_up == 0


# ---------------------------------------------------------------- with RabbitMQ


@pytest.fixture
async def tap(broker: RabbitBroker) -> str:
    """A throwaway queue bound to every event on abtal.events."""
    name = f"tap.{uuid4().hex[:8]}"
    exchange = await broker.declare_exchange(EVENTS_EXCHANGE)
    queue = await broker.declare_queue(RabbitQueue(name, auto_delete=True))
    await queue.bind(exchange, routing_key="#")
    return name


async def test_events_reach_rabbitmq_routed_by_type_with_the_request_trace(
    db: Database, broker: RabbitBroker, tap: str
) -> None:
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    with provider.get_tracer("test").start_as_current_span("POST /curation/v1/publications"):
        [event] = await _record(db, "result.published.v1")
    relay = OutboxRelay(db, RabbitEventPublisher(broker), tracer_provider=provider)

    assert await relay.relay_batch() == 1

    message = await eventually(lambda: _get(broker, tap), until=lambda m: m is not None)
    assert message is not None
    body, properties = message
    assert EventEnvelope.model_validate(body) == event
    assert properties["routing_key"] == "result.published.v1"
    assert properties["message_id"] == str(event.event_id)
    assert properties["delivery_mode"] == 2  # persistent
    request_span, publish_span = sorted(spans.get_finished_spans(), key=lambda s: s.start_time or 0)
    assert publish_span.parent is not None
    assert publish_span.parent.span_id == request_span.context.span_id
    assert publish_span.kind is trace.SpanKind.PRODUCER
    traceparent = properties["headers"]["traceparent"]
    assert traceparent.split("-")[1] == f"{request_span.context.trace_id:032x}"


async def _get(broker: RabbitBroker, queue: str) -> tuple[Any, dict[str, Any]] | None:
    declared = await broker.declare_queue(RabbitQueue(queue, auto_delete=True))
    message = await declared.get(fail=False, no_ack=True)
    if message is None:
        return None
    properties = {
        "routing_key": message.routing_key,
        "message_id": message.message_id,
        "delivery_mode": int(message.delivery_mode),
        "headers": message.headers,
    }
    return json.loads(message.body), properties


def _gauge(reader: InMemoryMetricReader, name: str) -> float:
    data = reader.get_metrics_data()
    assert data is not None
    for resource_metrics in data.resource_metrics:
        for scope_metrics in resource_metrics.scope_metrics:
            for metric in scope_metrics.metrics:
                if metric.name == name:
                    return float(metric.data.data_points[-1].value)  # type: ignore[union-attr]
    raise AssertionError(f"no metric named {name}")
