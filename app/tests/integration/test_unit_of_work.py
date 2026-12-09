"""State changes and their events commit together, and the inbox lets each consumer act once."""

import pytest
from sqlalchemy import Table, func, select
from sqlalchemy.exc import IntegrityError

from abtal.platform.db import Database
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.inbox import inbox
from abtal.platform.outbox import outbox
from abtal.platform.unit_of_work import unit_of_work

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EDITOR = Actor(type="user", id="kc-editor-1", role="editor")


class BoomError(Exception):
    pass


async def _count(db: Database, table: Table) -> int:
    async with db.engine.connect() as connection:
        return int(await connection.scalar(select(func.count()).select_from(table)) or 0)


async def test_a_committed_unit_of_work_leaves_its_event_in_the_outbox(db: Database) -> None:
    result_id = new_id()
    event = new_event("result.published.v1", {"result_id": result_id}, EDITOR)

    async with unit_of_work(db) as uow:
        await uow.record_event(event, aggregate_id=result_id)

    async with db.engine.connect() as connection:
        row = (await connection.execute(select(outbox))).mappings().one()
    assert row["id"] == event.event_id
    assert (row["aggregate_type"], row["aggregate_id"]) == ("result", str(result_id))
    assert row["event_type"] == "result.published.v1"
    assert row["payload"] == {"result_id": str(result_id)}
    assert row["actor"] == {"type": "user", "id": "kc-editor-1", "role": "editor"}
    assert row["created_at"] == event.occurred_at
    assert row["sent_at"] is None


async def test_a_failed_unit_of_work_leaves_neither_change_nor_event(db: Database) -> None:
    async def change_then_fail() -> None:
        async with unit_of_work(db) as uow:
            # Stands in for a module's state change until module tables exist (step 7).
            await uow.session.execute(
                inbox.insert().values(consumer="state_change", event_id=new_id())
            )
            await uow.record_event(
                new_event("result.published.v1", {}, EDITOR), aggregate_id=new_id()
            )
            raise BoomError

    with pytest.raises(BoomError):
        await change_then_fail()

    assert await _count(db, outbox) == 0
    assert await _count(db, inbox) == 0


async def test_each_consumer_claims_an_event_once(db: Database) -> None:
    event_id = new_id()

    async with unit_of_work(db) as uow:
        first = await uow.claim_event("rankings", event_id)
    async with unit_of_work(db) as uow:
        again = await uow.claim_event("rankings", event_id)
    async with unit_of_work(db) as uow:
        other_consumer = await uow.claim_event("search", event_id)

    assert (first, again, other_consumer) == (True, False, True)
    async with db.engine.connect() as connection:
        assert await connection.scalar(select(func.count()).select_from(inbox)) == 2


async def test_a_claim_rolled_back_with_its_unit_of_work_can_be_made_again(db: Database) -> None:
    event_id = new_id()

    async def claim_then_fail() -> None:
        async with unit_of_work(db) as uow:
            assert await uow.claim_event("rankings", event_id)
            raise BoomError  # the handler failed: the event must be retried, not skipped

    with pytest.raises(BoomError):
        await claim_then_fail()

    async with unit_of_work(db) as uow:
        assert await uow.claim_event("rankings", event_id)


async def test_the_database_rejects_badly_named_event_types(db: Database) -> None:
    bad = new_event("result.published.v1", {}, EDITOR).model_copy(
        update={"event_type": "ResultPublished"}
    )

    async def record_bad() -> None:
        async with unit_of_work(db) as uow:
            await uow.record_event(bad, aggregate_id=new_id())

    with pytest.raises(IntegrityError, match="ck_outbox_event_type_format"):
        await record_bad()
