"""Alembic environment: runs migrations over an async engine, against every table's metadata."""

import asyncio

from alembic import context
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

# Import every module that defines tables, so autogenerate sees them all.
from abtal.modules.athletes import repository as athletes  # noqa: F401
from abtal.modules.competitions import repository as competitions  # noqa: F401
from abtal.modules.curation import repository as curation  # noqa: F401
from abtal.modules.rankings import repository as rankings  # noqa: F401
from abtal.platform import inbox, outbox  # noqa: F401
from abtal.platform.db import metadata
from abtal.platform.settings import Settings

config = context.config


def _database_url() -> str:
    url = config.attributes.get("database_url")
    return url if isinstance(url, str) else Settings().database_url.get_secret_value()


def _run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_async() -> None:
    engine = create_async_engine(_database_url(), poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(_run)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_database_url(), target_metadata=metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_async())
