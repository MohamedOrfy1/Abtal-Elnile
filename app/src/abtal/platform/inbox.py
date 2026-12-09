"""The inbox (ADR-005): each consumer records the events it has handled, in the same transaction
as its writes, so a redelivered event is skipped instead of applied twice.
"""

from uuid import UUID

from sqlalchemy import Column, DateTime, Table, Text, Uuid, func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.platform.db import metadata

inbox = Table(
    "inbox",
    metadata,
    Column("consumer", Text, primary_key=True),
    Column("event_id", Uuid, primary_key=True),
    Column("processed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


async def claim(session: AsyncSession, consumer: str, event_id: UUID) -> bool:
    """Record the event as handled by ``consumer``; False if it already was.

    A concurrent claim of the same event waits on the primary key until the first transaction
    ends, so at most one of them returns True.
    """
    result = await session.execute(
        insert(inbox)
        .values(consumer=consumer, event_id=event_id)
        .on_conflict_do_nothing()
        .returning(inbox.c.event_id)
    )
    return result.first() is not None
