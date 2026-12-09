"""Consumer wiring rules that need no broker: names, bindings and attempt counting.
Delivery itself is covered by tests/integration/test_consumers.py against real RabbitMQ.
"""

from typing import Any

import pytest

from abtal.platform.consumers import (
    ConsumerQueues,
    EventConsumer,
    RetryPolicy,
    can_match_event_types,
    previous_attempts,
    subscribe,
)
from abtal.platform.db import Database
from abtal.platform.events import EventEnvelope
from abtal.platform.messaging import create_broker
from abtal.platform.unit_of_work import UnitOfWork

pytestmark = pytest.mark.unit


class Consumer(EventConsumer):
    def __init__(self, name: str, bindings: tuple[str, ...]) -> None:
        self.name = name
        self.bindings = bindings

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        return None


def _subscribe(consumer: EventConsumer) -> None:
    subscribe(
        create_broker("amqp://localhost/"),  # registering a subscriber does not connect
        consumer,
        Database("postgresql+asyncpg://localhost/abtal"),
        RetryPolicy(),
    )


@pytest.mark.parametrize(
    ("pattern", "matches"),
    [
        ("result.#", True),
        ("#", True),
        ("athlete.merged.*", True),
        ("*.*.v1", True),
        ("result.*", False),  # `*` is one word; event types have three
        ("result.published.v1.extra", False),
    ],
)
def test_bindings_must_be_able_to_match_three_word_event_types(pattern: str, matches: bool) -> None:
    assert can_match_event_types(pattern) is matches


def test_subscribe_accepts_a_valid_consumer() -> None:
    _subscribe(Consumer("rankings", ("result.#", "athlete.merged.*")))


@pytest.mark.parametrize(
    ("consumer", "message"),
    [
        (Consumer("Rankings", ("result.#",)), "must match"),
        (Consumer("rank-ings", ("result.#",)), "must match"),
        (Consumer("rankings", ()), "no bindings"),
        (Consumer("rankings", ("result.*",)), "can never match"),
    ],
)
def test_subscribe_rejects_misconfigured_consumers(consumer: EventConsumer, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _subscribe(consumer)


def test_each_consumer_gets_main_retry_and_dead_letter_queues() -> None:
    assert ConsumerQueues.of("rankings") == ConsumerQueues(
        main="rankings.q", retry="rankings.retry", dead="rankings.dlq"
    )


@pytest.mark.parametrize(
    ("headers", "attempts"),
    [
        ({}, 0),
        ({"x-death": []}, 0),
        ({"x-death": [{"queue": "rankings.q", "reason": "rejected", "count": 2}]}, 2),
        ({"x-death": [{"queue": b"rankings.q", "reason": b"rejected", "count": 3}]}, 3),
        (
            {
                "x-death": [
                    {"queue": "rankings.retry", "reason": "expired", "count": 4},
                    {"queue": "rankings.q", "reason": "rejected", "count": 4},
                ]
            },
            4,
        ),
        ({"x-death": [{"queue": "search.q", "reason": "rejected", "count": 9}]}, 0),
    ],
)
def test_previous_attempts_come_from_rejections_by_the_main_queue(
    headers: dict[str, Any], attempts: int
) -> None:
    assert previous_attempts(headers, "rankings.q") == attempts
