"""The unit of work: one database transaction that commits state changes and their events together.

    async with unit_of_work(db) as uow:
        await results.publish(uow.session, ...)
        await uow.record_event(new_event("result.published.v1", payload, actor), aggregate_id=rid)

It commits when the block ends and rolls back if it raises, so an event is in the outbox exactly
when the change it describes is in the database (CLAUDE.md invariant).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from abtal.platform import inbox, outbox
from abtal.platform.db import Database
from abtal.platform.events import EventEnvelope


class UnitOfWork:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def record_event(self, event: EventEnvelope, *, aggregate_id: UUID | str) -> None:
        """Add ``event`` to the outbox, in this transaction."""
        await outbox.append(self.session, event, aggregate_id=str(aggregate_id))

    async def claim_event(self, consumer: str, event_id: UUID) -> bool:
        """For consumers: mark the event handled; False means it already was, so skip it."""
        return await inbox.claim(self.session, consumer, event_id)


@asynccontextmanager
async def unit_of_work(database: Database) -> AsyncIterator[UnitOfWork]:
    async with database.sessions() as session, session.begin():
        yield UnitOfWork(session)
