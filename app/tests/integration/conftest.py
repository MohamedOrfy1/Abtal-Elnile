"""Real Postgres, RabbitMQ, Redis and Meilisearch in containers (Testcontainers), never mocks for
the database.

The images are read from compose.yaml, so tests and the local stack always run the same versions.
Containers start once per session; each test gets a clean database and its own queues.
"""

import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import httpx2
import pytest
import yaml
from faststream.rabbit import RabbitBroker
from sqlalchemy import text
from testcontainers.community.postgres import PostgresContainer
from testcontainers.community.rabbitmq import RabbitMqContainer
from testcontainers.community.redis import RedisContainer
from testcontainers.core.container import DockerContainer

from abtal import migrations
from abtal.platform.db import Database
from abtal.platform.messaging import create_broker

COMPOSE_FILE = Path(__file__).resolve().parents[3] / "compose.yaml"


def compose_image(service: str) -> str:
    image: str = yaml.safe_load(COMPOSE_FILE.read_text())["services"][service]["image"]
    return image


@pytest.fixture(scope="session")
def anyio_backend() -> str:
    return "asyncio"


@pytest.fixture(scope="session")
def postgres_container() -> Iterator[PostgresContainer]:
    container = PostgresContainer(
        compose_image("postgres"),
        username="abtal",
        password="abtal",
        dbname="abtal",
        driver="asyncpg",
    )
    with container:
        yield container


@pytest.fixture(scope="session")
def postgres_url(postgres_container: PostgresContainer) -> str:
    """The test database, migrated to head once per session."""
    url = postgres_container.get_connection_url()
    migrations.upgrade(url)
    return url


@pytest.fixture(scope="session")
def rabbitmq_url() -> Iterator[str]:
    container = RabbitMqContainer(compose_image("rabbitmq"), username="abtal", password="abtal")
    with container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(container.port)
        yield f"amqp://abtal:abtal@{host}:{port}/"


@pytest.fixture(scope="session")
def redis_url() -> Iterator[str]:
    with RedisContainer(compose_image("redis")) as container:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(container.port)
        yield f"redis://{host}:{port}/0"


MEILI_KEY = "test-master-key"


@pytest.fixture(scope="session")
def meili_url() -> Iterator[str]:
    container = (
        DockerContainer(compose_image("meilisearch"))
        .with_env("MEILI_MASTER_KEY", MEILI_KEY)
        .with_env("MEILI_NO_ANALYTICS", "true")
        .with_exposed_ports(7700)
    )
    with container:
        url = f"http://{container.get_container_host_ip()}:{container.get_exposed_port(7700)}"
        for _ in range(100):
            try:
                if httpx2.get(f"{url}/health", timeout=1).status_code == httpx2.codes.OK:
                    break
            except httpx2.HTTPError:
                pass
            time.sleep(0.2)
        yield url


@pytest.fixture
async def db(postgres_url: str) -> AsyncIterator[Database]:
    """The migrated test database, emptied before the test (whatever ran earlier) and after."""
    database = Database(postgres_url)
    await _empty(database)
    try:
        yield database
    finally:
        await _empty(database)
        await database.dispose()


async def _empty(database: Database) -> None:
    async with database.engine.begin() as connection:
        tables = await connection.scalars(
            text(
                "SELECT tablename FROM pg_tables"
                " WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
            )
        )
        await connection.execute(text(f"TRUNCATE {', '.join(tables)} CASCADE"))


@pytest.fixture
async def broker(rabbitmq_url: str) -> AsyncIterator[RabbitBroker]:
    mq = create_broker(rabbitmq_url)
    await mq.connect()
    try:
        yield mq
    finally:
        await mq.stop()
