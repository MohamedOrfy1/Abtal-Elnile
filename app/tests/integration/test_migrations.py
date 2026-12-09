"""Migrations go up and down cleanly, and the table definitions match what they create."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import anyio
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, inspect, make_url, text
from sqlalchemy.ext.asyncio import create_async_engine

from abtal import migrations
from abtal.platform import inbox, outbox  # noqa: F401  (registers the tables on metadata)
from abtal.platform.db import metadata

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
async def scratch_url(postgres_url: str) -> AsyncIterator[str]:
    """A fresh, empty database in the shared container, dropped afterwards."""
    name = f"scratch_{uuid4().hex[:12]}"
    admin = create_async_engine(postgres_url, isolation_level="AUTOCOMMIT")
    async with admin.connect() as connection:
        await connection.execute(text(f'CREATE DATABASE "{name}"'))
    try:
        yield make_url(postgres_url).set(database=name).render_as_string(hide_password=False)
    finally:
        async with admin.connect() as connection:
            await connection.execute(text(f'DROP DATABASE "{name}" WITH (FORCE)'))
        await admin.dispose()


async def _inspect[T](url: str, look: Any) -> T:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            result: T = await connection.run_sync(look)
            return result
    finally:
        await engine.dispose()


def _table_names(connection: Connection) -> set[str]:
    return set(inspect(connection).get_table_names())


def _schema_diff(connection: Connection) -> list[Any]:
    context = MigrationContext.configure(
        connection, opts={"compare_type": True, "compare_server_default": True}
    )
    return list(compare_metadata(context, metadata))


async def test_upgrade_creates_the_platform_tables_and_downgrade_removes_them(
    scratch_url: str,
) -> None:
    # Alembic's env.py runs its own event loop, so it runs in a worker thread here.
    await anyio.to_thread.run_sync(migrations.upgrade, scratch_url)
    after_upgrade: set[str] = await _inspect(scratch_url, _table_names)

    await anyio.to_thread.run_sync(migrations.downgrade, scratch_url, "base")
    after_downgrade: set[str] = await _inspect(scratch_url, _table_names)

    await anyio.to_thread.run_sync(migrations.upgrade, scratch_url)
    after_reupgrade: set[str] = await _inspect(scratch_url, _table_names)

    assert after_upgrade == {"alembic_version", "outbox", "inbox"}
    assert after_downgrade == {"alembic_version"}
    assert after_reupgrade == after_upgrade


async def test_table_definitions_match_the_migrations(scratch_url: str) -> None:
    await anyio.to_thread.run_sync(migrations.upgrade, scratch_url)

    diff: list[Any] = await _inspect(scratch_url, _schema_diff)

    assert diff == [], "models and migrations disagree; write a migration for the change"
