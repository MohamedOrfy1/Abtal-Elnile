"""RabbitMQ through FastStream (ADR-005): the events exchange, the broker and the publisher.

One topic exchange, ``abtal.events``, routed by event type (domain model: "Routing").
"""

import logging
from typing import Any

from faststream.rabbit import Channel, ExchangeType, RabbitBroker, RabbitExchange
from opentelemetry import propagate

from abtal.platform.events import EventEnvelope

EVENTS_EXCHANGE = RabbitExchange("abtal.events", type=ExchangeType.TOPIC, durable=True)
PREFETCH_COUNT = 10


def create_broker(url: str) -> RabbitBroker:
    return RabbitBroker(
        url,
        # Publisher confirms are on by default; prefetch bounds work in flight per consumer.
        default_channel=Channel(prefetch_count=PREFETCH_COUNT),
        # FastStream logs every message at this level; DEBUG keeps that out of normal logs.
        log_level=logging.DEBUG,
        graceful_timeout=15.0,
    )


async def check_ready(broker: RabbitBroker) -> None:
    """Readiness check: raises unless the broker connection answers."""
    if not await broker.ping(timeout=1.0):
        raise ConnectionError("RabbitMQ is not reachable")


class RabbitEventPublisher:
    """Publishes events to ``abtal.events`` with publisher confirms.

    The current trace context goes into the message headers, so a consumer's span continues the
    trace of whoever published (the relay, which continues the original request).
    """

    def __init__(self, broker: RabbitBroker) -> None:
        self._broker = broker

    async def publish(self, event: EventEnvelope) -> None:
        headers: dict[str, Any] = {}
        propagate.inject(headers)
        await self._broker.publish(
            event.model_dump(mode="json"),
            exchange=EVENTS_EXCHANGE,
            routing_key=event.event_type,
            message_id=str(event.event_id),
            message_type=event.event_type,
            timestamp=event.occurred_at,
            content_type="application/json",
            headers=headers,
            persist=True,
            mandatory=False,  # an event nobody subscribes to yet is fine
        )
