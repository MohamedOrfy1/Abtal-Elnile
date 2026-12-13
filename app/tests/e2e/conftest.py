"""The compose stack's services, as the end-to-end tests reach them (`just e2e`).

The API runs in-process against the stack's Postgres, in a database of its own (``abtal_e2e``,
recreated once per run) so the local data is left alone; Keycloak and Redis are the stack's.
"""

import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from abtal import migrations
from abtal.modules.competitions import service as competitions
from abtal.platform.db import Database
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import load_registry

POSTGRES_PORT = int(os.environ.get("ABTAL_POSTGRES_PORT", "5432"))
KEYCLOAK = f"http://localhost:{int(os.environ.get('ABTAL_KEYCLOAK_PORT', '8080'))}"
ISSUER = f"{KEYCLOAK}/realms/abtal"
DATABASE = "abtal_e2e"
REDIS_PORT = int(os.environ.get("ABTAL_REDIS_PORT", "6379"))


async def _recreate_database() -> None:
    admin = create_async_engine(
        f"postgresql+asyncpg://abtal:abtal@localhost:{POSTGRES_PORT}/postgres",
        isolation_level="AUTOCOMMIT",  # CREATE DATABASE can't run inside a transaction
    )
    try:
        async with admin.connect() as connection:
            await connection.execute(text(f"DROP DATABASE IF EXISTS {DATABASE} WITH (FORCE)"))
            await connection.execute(text(f"CREATE DATABASE {DATABASE}"))
    finally:
        await admin.dispose()


async def _sync_catalog(url: str) -> None:
    database = Database(url)
    try:
        async with unit_of_work(database) as uow:
            await competitions.sync_catalog(uow, load_registry())
    finally:
        await database.dispose()


@pytest.fixture(scope="session")
def database_url() -> str:
    asyncio.run(_recreate_database())
    url = f"postgresql+asyncpg://abtal:abtal@localhost:{POSTGRES_PORT}/{DATABASE}"
    migrations.upgrade(url)
    asyncio.run(_sync_catalog(url))
    return url
