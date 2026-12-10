"""Consumers process each event effectively once: duplicates are skipped, failures are retried,
and what keeps failing ends up in the consumer's dead-letter queue.
"""

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest
from faststream.rabbit import RabbitBroker, RabbitQueue
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import func, select

from abtal.platform.consumers import (
    ConsumerQueues,
    EventConsumer,
    RetryPolicy,
    declare_topology,
    subscribe,
)
from abtal.platform.db import Database
from abtal.platform.events import Actor, EventEnvelope, new_event
from abtal.platform.ids import new_id
from abtal.platform.inbox import inbox
from abtal.platform.messaging import EVENTS_EXCHANGE, RabbitEventPublisher
from abtal.platform.outbox import outbox
from abtal.platform.relay import OutboxRelay
from abtal.platform.unit_of_work import UnitOfWork, unit_of_work
from tests.integration.helpers import eventually

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

SYSTEM = Actor.system("test")
FAST_RETRIES = RetryPolicy(max_attempts=3, delay_s=0.2)


class Recorder(EventConsumer):
    """Handles ``result.#``; fails its first ``fail_times`` attempts; can record a follow-up."""

    def __init__(self, *, fail_times: int = 0, follow_up: str | None = None) -> None:
        self.name = f"test_{uuid4().hex[:10]}"
        self.bindings = ("result.#",)
        self.fail_times = fail_times
        self.follow_up = follow_up
        self.attempts = 0
        self.handled: list[EventEnvelope] = []

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        self.attempts += 1
        if self.attempts <= self.fail_times:
            raise RuntimeError(f"attempt {self.attempts} failed")
        if self.follow_up:
            await uow.record_event(
                new_event(self.follow_up, {"after": str(event.event_id)}, SYSTEM),
                aggregate_id=event.event_id,
            )
        self.handled.append(event)


@pytest.fixture
def start(broker: RabbitBroker, db: Database) -> Callable[..., Any]:
    async def _start(consumer: Recorder, *, tracer_provider: TracerProvider | None = None) -> None:
        subscribe(broker, consumer, db, FAST_RETRIES, tracer_provider=tracer_provider)
        await declare_topology(broker, [consumer], FAST_RETRIES)
        await broker.start()

    return _start


@pytest.fixture
async def publisher(broker: RabbitBroker) -> RabbitEventPublisher:
    await broker.declare_exchange(EVENTS_EXCHANGE)
    return RabbitEventPublisher(broker)


async def _inbox_count(db: Database, consumer: str) -> int:
    async with db.engine.connect() as connection:
        count = await connection.scalar(
            select(func.count()).select_from(inbox).where(inbox.c.consumer == consumer)
        )
        return int(count or 0)


async def _drain(broker: RabbitBroker, queue: str) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    declared = await broker.declare_queue(RabbitQueue(queue, durable=True, declare=False))
    messages = []
    while (message := await declared.get(fail=False, no_ack=True)) is not None:
        messages.append((json.loads(message.body), dict(message.headers)))
    return messages


async def test_an_event_is_handled_and_recorded_in_the_inbox(
    db: Database, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder()
    await start(consumer)
    event = new_event("result.published.v1", {"result_id": str(new_id())}, SYSTEM)

    await publisher.publish(event)

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 1)
    assert consumer.handled == [event]


async def test_a_duplicate_delivery_is_skipped(
    db: Database, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder()
    await start(consumer)
    event = new_event("result.published.v1", {}, SYSTEM)
    later = new_event("result.retracted.v1", {}, SYSTEM)

    await publisher.publish(event)
    await publisher.publish(event)  # the relay may publish twice after a crash
    await publisher.publish(later)  # handled after both copies, so they have been seen

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 2)
    assert consumer.handled == [event, later]


async def test_events_outside_the_bindings_are_not_delivered(
    db: Database, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder()
    await start(consumer)

    await publisher.publish(new_event("athlete.merged.v1", {}, SYSTEM))
    await publisher.publish(marker := new_event("result.published.v1", {}, SYSTEM))

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 1)
    assert consumer.handled == [marker]


async def test_a_transient_failure_is_retried_after_the_delay(
    db: Database, broker: RabbitBroker, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder(fail_times=1)
    await start(consumer)
    event = new_event("result.published.v1", {}, SYSTEM)

    await publisher.publish(event)

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 1)
    assert (consumer.attempts, consumer.handled) == (2, [event])
    assert await _drain(broker, ConsumerQueues.of(consumer.name).dead) == []


async def test_an_event_that_keeps_failing_goes_to_the_dead_letter_queue(
    db: Database, broker: RabbitBroker, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder(fail_times=99)
    await start(consumer)
    event = new_event("result.published.v1", {}, SYSTEM)

    await publisher.publish(event)

    dead_queue = ConsumerQueues.of(consumer.name).dead
    [(body, headers)] = await eventually(lambda: _drain(broker, dead_queue))
    assert EventEnvelope.model_validate(body) == event
    assert headers["x-abtal-attempts"] == FAST_RETRIES.max_attempts
    assert headers["x-abtal-error"] == "RuntimeError: attempt 3 failed"
    assert headers["x-abtal-consumer"] == consumer.name
    assert consumer.attempts == FAST_RETRIES.max_attempts
    assert await _inbox_count(db, consumer.name) == 0  # every failed attempt rolled back


async def test_a_message_that_is_not_an_event_goes_straight_to_the_dead_letter_queue(
    broker: RabbitBroker, start: Any
) -> None:
    consumer = Recorder()
    await start(consumer)

    await broker.publish(
        {"hello": "world"}, queue=ConsumerQueues.of(consumer.name).main, message_id="junk-1"
    )

    dead_queue = ConsumerQueues.of(consumer.name).dead
    [(body, headers)] = await eventually(lambda: _drain(broker, dead_queue))
    assert body == {"hello": "world"}
    assert headers["x-abtal-error"].startswith("invalid event")
    assert consumer.attempts == 0


async def test_events_a_handler_records_commit_with_its_inbox_claim(
    db: Database, publisher: RabbitEventPublisher, start: Any
) -> None:
    consumer = Recorder(fail_times=1, follow_up="ranking.recomputed.v1")
    await start(consumer)

    await publisher.publish(new_event("result.published.v1", {}, SYSTEM))

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 1)
    async with db.engine.connect() as connection:
        follow_ups = (await connection.scalars(select(outbox.c.event_type))).all()
    assert follow_ups == ["ranking.recomputed.v1"]  # once: the failed attempt left nothing


async def test_one_trace_runs_from_the_request_through_the_relay_to_the_consumer(
    db: Database, broker: RabbitBroker, start: Any
) -> None:
    spans = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(spans))
    consumer = Recorder()
    await start(consumer, tracer_provider=provider)
    await broker.declare_exchange(EVENTS_EXCHANGE)

    with provider.get_tracer("test").start_as_current_span("POST /curation/v1/publications"):
        async with unit_of_work(db) as uow:
            await uow.record_event(
                new_event("result.published.v1", {}, SYSTEM), aggregate_id=new_id()
            )
    relay = OutboxRelay(db, RabbitEventPublisher(broker), tracer_provider=provider)
    await relay.relay_batch()

    await eventually(lambda: _inbox_count(db, consumer.name), until=lambda n: n == 1)
    finished = await eventually(lambda: _finished(spans), until=lambda found: len(found) == 3)
    request, publish, process = sorted(finished, key=lambda span: span.start_time or 0)
    assert {span.context.trace_id for span in finished} == {request.context.trace_id}
    assert publish.parent is not None
    assert publish.parent.span_id == request.context.span_id
    assert process.parent is not None
    assert process.parent.span_id == publish.context.span_id
    assert process.name == "result.published.v1 process"


async def _finished(spans: InMemorySpanExporter) -> list[Any]:
    return list(spans.get_finished_spans())
