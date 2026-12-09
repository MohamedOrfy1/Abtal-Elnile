"""The transactional outbox (ADR-005): events are rows written in the same transaction as the
state change they describe. The relay publishes unsent rows to RabbitMQ.
"""

from typing import Protocol

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    Index,
    RowMapping,
    Table,
    Text,
    Uuid,
    insert,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.platform.db import metadata
from abtal.platform.events import EVENT_TYPE_PATTERN, EventEnvelope

outbox = Table(
    "outbox",
    metadata,
    Column("id", Uuid, primary_key=True, comment="The event_id (UUIDv7, so rows sort by time)"),
    Column("aggregate_type", Text, nullable=False),
    Column("aggregate_id", Text, nullable=False),
    Column("event_type", Text, nullable=False),
    Column("payload", JSONB, nullable=False),
    Column("actor", JSONB, nullable=False),
    Column("trace_context", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", DateTime(timezone=True), nullable=False, comment="occurred_at"),
    Column("sent_at", DateTime(timezone=True)),
    CheckConstraint(f"event_type ~ '{EVENT_TYPE_PATTERN}'", name="event_type_format"),
    # The relay only ever reads unsent rows, oldest first.
    Index("ix_outbox_unsent", "id", postgresql_where=text("sent_at IS NULL")),
)


class EventPublisher(Protocol):
    async def publish(self, event: EventEnvelope) -> None:
        """Send the event; return only once the broker has confirmed it."""


async def append(session: AsyncSession, event: EventEnvelope, *, aggregate_id: str) -> None:
    data = event.model_dump(mode="json")
    await session.execute(
        insert(outbox).values(
            id=event.event_id,
            aggregate_type=event.aggregate_type,
            aggregate_id=aggregate_id,
            event_type=event.event_type,
            payload=data["payload"],
            actor=data["actor"],
            trace_context=event.trace_context,
            created_at=event.occurred_at,
        )
    )


def envelope_from_row(row: RowMapping) -> EventEnvelope:
    return EventEnvelope(
        event_id=row["id"],
        event_type=row["event_type"],
        occurred_at=row["created_at"],
        actor=row["actor"],
        trace_context=row["trace_context"],
        payload=row["payload"],
    )
