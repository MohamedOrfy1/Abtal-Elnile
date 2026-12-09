"""Run modes against real Postgres and RabbitMQ: readiness, the relay loop, ``abtal migrate``."""

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from abtal import main
from abtal.app import create_app
from abtal.platform.db import Database
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.outbox import outbox
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.workers import create_relay_app, create_worker_app

pytestmark = pytest.mark.integration


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, postgres_url: str, rabbitmq_url: str) -> Settings:
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    monkeypatch.setenv("ABTAL_RABBITMQ_URL", rabbitmq_url)
    monkeypatch.setenv("ABTAL_RELAY_POLL_INTERVAL_S", "0.05")
    return Settings()


def test_api_is_ready_when_postgres_is(settings: Settings) -> None:
    with TestClient(create_app(settings)) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["checks"] == {"postgres": {"status": "ok", "error": None}}


@pytest.mark.parametrize("create", [create_worker_app, create_relay_app])
def test_worker_and_relay_are_ready_when_postgres_and_rabbitmq_are(
    settings: Settings, create: type
) -> None:
    with TestClient(create(settings)) as client:
        response = client.get("/health/ready")

    assert response.status_code == 200
    assert set(response.json()["checks"]) == {"postgres", "rabbitmq"}


def test_the_relay_mode_publishes_events_while_it_runs(settings: Settings) -> None:
    async def record() -> None:
        database = Database(settings.database_url.get_secret_value())
        async with unit_of_work(database) as uow:
            await uow.record_event(
                new_event("result.published.v1", {}, Actor.system("test")), aggregate_id=new_id()
            )
        await database.dispose()

    async def unsent() -> int:
        database = Database(settings.database_url.get_secret_value())
        async with database.engine.connect() as connection:
            rows = await connection.scalars(select(outbox.c.id).where(outbox.c.sent_at.is_(None)))
            count = len(rows.all())
        await database.dispose()
        return count

    with TestClient(create_relay_app(settings)):
        asyncio.run(record())
        for _ in range(100):
            if asyncio.run(unsent()) == 0:
                break
            asyncio.run(asyncio.sleep(0.05))

    assert asyncio.run(unsent()) == 0


def test_migrate_mode_is_idempotent(settings: Settings) -> None:
    assert settings.database_url  # already at head from the session fixture
    assert main.main(["migrate"]) == 0
    assert main.main(["migrate"]) == 0
