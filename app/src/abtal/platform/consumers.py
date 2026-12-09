"""Event consumers (ADR-005): at-least-once delivery, effectively-once processing.

A module subclasses ``EventConsumer`` and implements ``handle``. Every delivery runs in one unit of
work that first claims the event in the inbox, so a duplicate is acknowledged and skipped, and a
handler's writes (and any events it records) commit together with that claim.

Each consumer owns three queues (domain model: "Routing"):

- ``<name>.q``, bound to ``abtal.events`` for each of its routing keys;
- ``<name>.retry``, where a failed message waits ``retry_delay_s`` before going back to ``.q``;
- ``<name>.dlq``, where a message lands after ``max_attempts`` failures, or at once if it is not
  a valid event. Anything in a DLQ raises an alert (infra plan: monitoring).
"""

import re
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Self

import structlog
from faststream import AckPolicy
from faststream.rabbit import RabbitBroker, RabbitQueue
from faststream.rabbit.annotations import RabbitMessage
from opentelemetry import propagate, trace
from pydantic import ValidationError

from abtal.platform.db import Database
from abtal.platform.events import EventEnvelope
from abtal.platform.messaging import EVENTS_EXCHANGE
from abtal.platform.unit_of_work import UnitOfWork, unit_of_work

CONSUMER_NAME = re.compile(r"^[a-z][a-z0-9_]*$")
EVENT_TYPE_WORDS = 3  # <aggregate>.<past_tense_verb>.v<N>

logger = structlog.get_logger(__name__)


class EventConsumer(ABC):
    name: str
    """Queue prefix and inbox key, for example ``rankings``."""

    bindings: tuple[str, ...]
    """Topic patterns on ``abtal.events``, e.g. ``("result.#", "athlete.merged.*")``.

    Event types have three words (``result.published.v1``) and ``*`` matches exactly one, so
    ``result.*`` would match nothing; ``subscribe`` rejects such patterns.
    """

    @abstractmethod
    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        """Apply the event within ``uow``. Raise to have it retried."""


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 5
    delay_s: float = 10.0


@dataclass(frozen=True)
class ConsumerQueues:
    main: str
    retry: str
    dead: str

    @classmethod
    def of(cls, consumer_name: str) -> Self:
        return cls(f"{consumer_name}.q", f"{consumer_name}.retry", f"{consumer_name}.dlq")


def _main_queue(queues: ConsumerQueues) -> RabbitQueue:
    # A rejected message is dead-lettered to the retry queue rather than dropped.
    return RabbitQueue(
        queues.main,
        durable=True,
        arguments={"x-dead-letter-exchange": "", "x-dead-letter-routing-key": queues.retry},
    )


def _retry_queue(queues: ConsumerQueues, policy: RetryPolicy) -> RabbitQueue:
    # Nobody consumes this queue: messages expire after the delay and go back to the main queue.
    return RabbitQueue(
        queues.retry,
        durable=True,
        arguments={
            "x-message-ttl": int(policy.delay_s * 1000),
            "x-dead-letter-exchange": "",
            "x-dead-letter-routing-key": queues.main,
        },
    )


async def declare_topology(
    broker: RabbitBroker, consumers: Iterable[EventConsumer], policy: RetryPolicy
) -> None:
    """Declare the exchange and every consumer's queues and bindings. Idempotent."""
    exchange = await broker.declare_exchange(EVENTS_EXCHANGE)
    for consumer in consumers:
        queues = ConsumerQueues.of(consumer.name)
        await broker.declare_queue(RabbitQueue(queues.dead, durable=True))
        await broker.declare_queue(_retry_queue(queues, policy))
        main = await broker.declare_queue(_main_queue(queues))
        for routing_key in consumer.bindings:
            await main.bind(exchange, routing_key=routing_key)


def subscribe(
    broker: RabbitBroker,
    consumer: EventConsumer,
    database: Database,
    policy: RetryPolicy,
    *,
    tracer_provider: trace.TracerProvider | None = None,
) -> None:
    """Register ``consumer`` with the broker; call before ``broker.start()``."""
    if not CONSUMER_NAME.fullmatch(consumer.name):
        raise ValueError(f"consumer name {consumer.name!r} must match {CONSUMER_NAME.pattern}")
    if not consumer.bindings:
        raise ValueError(f"consumer {consumer.name!r} has no bindings")
    for pattern in consumer.bindings:
        if not can_match_event_types(pattern):
            raise ValueError(
                f"binding {pattern!r} of {consumer.name!r} can never match an event type "
                "(<aggregate>.<verb>.v<N>: three words); use e.g. 'result.#' or 'result.*.*'"
            )

    delivery = _Delivery(
        broker,
        consumer,
        database,
        policy,
        trace.get_tracer(__name__, tracer_provider=tracer_provider),
    )

    async def on_message(message: RabbitMessage) -> None:
        await delivery.process(message)

    broker.subscriber(
        _main_queue(delivery.queues), ack_policy=AckPolicy.MANUAL, title=consumer.name
    )(on_message)


def can_match_event_types(pattern: str) -> bool:
    """Whether a topic pattern can match a three-word event type at all."""
    words = pattern.split(".")
    return "#" in words or len(words) == EVENT_TYPE_WORDS


def previous_attempts(headers: Mapping[str, Any], queue: str) -> int:
    """How many times ``queue`` has already rejected this message, from RabbitMQ's x-death."""
    for death in headers.get("x-death") or ():
        if _text(death.get("queue")) == queue and _text(death.get("reason")) == "rejected":
            return int(death.get("count", 0))
    return 0


def _text(value: object) -> str | None:
    return value.decode() if isinstance(value, bytes) else value if isinstance(value, str) else None


class _Delivery:
    def __init__(
        self,
        broker: RabbitBroker,
        consumer: EventConsumer,
        database: Database,
        policy: RetryPolicy,
        tracer: trace.Tracer,
    ) -> None:
        self.broker = broker
        self.consumer = consumer
        self.database = database
        self.policy = policy
        self.tracer = tracer
        self.queues = ConsumerQueues.of(consumer.name)
        self.log = logger.bind(consumer=consumer.name)

    async def process(self, message: RabbitMessage) -> None:
        headers = dict(message.headers or {})
        try:
            event = EventEnvelope.model_validate_json(message.body)
        except ValidationError as exc:
            self.log.error("consumer.invalid_event", message_id=message.message_id)
            await self._dead_letter(message, headers, reason=f"invalid event: {exc}", attempts=1)
            await message.ack()
            return

        with self.tracer.start_as_current_span(
            f"{event.event_type} process",
            context=propagate.extract(headers),
            kind=trace.SpanKind.CONSUMER,
            attributes={
                "messaging.system": "rabbitmq",
                "messaging.operation.type": "process",
                "messaging.destination.name": self.queues.main,
                "messaging.message.id": str(event.event_id),
            },
        ) as span:
            try:
                async with unit_of_work(self.database) as uow:
                    if await uow.claim_event(self.consumer.name, event.event_id):
                        await self.consumer.handle(event, uow)
                    else:
                        self.log.info("consumer.duplicate_skipped", event_id=str(event.event_id))
            except Exception as exc:
                span.record_exception(exc)
                span.set_status(trace.StatusCode.ERROR)
                await self._fail(message, headers, event, exc)
                return
            await message.ack()

    async def _fail(
        self,
        message: RabbitMessage,
        headers: dict[str, Any],
        event: EventEnvelope,
        exc: Exception,
    ) -> None:
        attempt = previous_attempts(headers, self.queues.main) + 1
        log = self.log.bind(event_id=str(event.event_id), event_type=event.event_type)
        if attempt >= self.policy.max_attempts:
            log.error("consumer.dead_lettered", attempt=attempt, exc_info=exc)
            reason = f"{type(exc).__name__}: {exc}"
            await self._dead_letter(message, headers, reason=reason, attempts=attempt)
            await message.ack()
        else:
            log.warning(
                "consumer.retrying",
                attempt=attempt,
                retry_in_s=self.policy.delay_s,
                error=f"{type(exc).__name__}: {exc}",
            )
            await message.reject(requeue=False)  # dead-letters to the retry queue

    async def _dead_letter(
        self, message: RabbitMessage, headers: dict[str, Any], *, reason: str, attempts: int
    ) -> None:
        kept = {key: value for key, value in headers.items() if key != "x-death"}
        await self.broker.publish(
            message.body,
            queue=self.queues.dead,
            message_id=message.message_id,
            content_type=message.content_type,
            headers={
                **kept,
                "x-abtal-consumer": self.consumer.name,
                "x-abtal-error": reason[:1000],
                "x-abtal-attempts": attempts,
            },
            persist=True,
        )
