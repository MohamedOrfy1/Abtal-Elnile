"""The curation slice with real Keycloak tokens (build steps 8 and 10): a curator uploads and
matches, an editor verifies and publishes, then corrects and retracts, and each step's event lands
in the outbox.

The API runs in-process against the compose stack's Postgres, in a database of its own
(``abtal_e2e``, recreated per run) so the local data is left alone. The worker's part, staging the
upload, is called directly: the relay and RabbitMQ path is covered by the integration tests.
Run with `just e2e`.
"""

import asyncio
import os
from collections.abc import Iterator
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from abtal import migrations
from abtal.app import create_app
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.platform.db import Database
from abtal.platform.outbox import outbox
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import load_registry

pytestmark = pytest.mark.e2e

POSTGRES_PORT = int(os.environ.get("ABTAL_POSTGRES_PORT", "5432"))
KEYCLOAK = f"http://localhost:{int(os.environ.get('ABTAL_KEYCLOAK_PORT', '8080'))}"
ISSUER = f"{KEYCLOAK}/realms/abtal"
DATABASE = "abtal_e2e"
CSV = (
    b"source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    b"athlete_name_en,placement_round\n"
    b"e2e-1,https://egsquash.example/e2e,E2E Open 2026,2026-11-20,singles,senior_women,1,"
    b"Farida Kamal,W\n"
)


def _token(username: str) -> str:
    response = httpx2.post(
        f"{ISSUER}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "abtal-dev",
            "username": username,
            "password": username,  # local users' passwords equal their usernames
        },
        timeout=10,
    )
    response.raise_for_status()
    token: str = response.json()["access_token"]
    return token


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


async def _stage(url: str, batch_id: UUID) -> None:
    database = Database(url)
    try:
        async with unit_of_work(database) as uow:
            await curation.stage_batch(uow, load_registry(), batch_id)
    finally:
        await database.dispose()


async def _result_events(url: str) -> list[str]:
    database = Database(url)
    try:
        async with database.engine.connect() as connection:
            rows = await connection.scalars(
                select(outbox.c.event_type)
                .where(outbox.c.event_type.startswith("result."))
                .order_by(outbox.c.id)
            )
            return list(rows)
    finally:
        await database.dispose()


@pytest.fixture(scope="module")
def database_url() -> str:
    asyncio.run(_recreate_database())
    url = f"postgresql+asyncpg://abtal:abtal@localhost:{POSTGRES_PORT}/{DATABASE}"
    migrations.upgrade(url)
    asyncio.run(_sync_catalog(url))
    return url


@pytest.fixture(scope="module")
def client(database_url: str) -> Iterator[TestClient]:
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("ABTAL_DATABASE_URL", database_url)
    monkeypatch.setenv("ABTAL_OIDC_ISSUER", ISSUER)
    try:
        with TestClient(create_app(Settings())) as http:
            yield http
    finally:
        monkeypatch.undo()


def test_a_csv_row_reaches_the_outbox_as_a_published_result(
    client: TestClient, database_url: str
) -> None:
    curator = {"Authorization": f"Bearer {_token('curator')}"}
    editor = {"Authorization": f"Bearer {_token('editor')}"}

    batch = client.post(
        "/curation/v1/batches",
        data={"sport": "squash"},
        files={"file": ("e2e.csv", CSV, "text/csv")},
        headers=curator,
    )
    assert batch.status_code == 202, batch.text
    asyncio.run(_stage(database_url, UUID(batch.json()["id"])))
    [row] = client.get(
        f"/curation/v1/staged-results?batch={batch.json()['id']}", headers=curator
    ).json()["items"]
    matched = client.post(
        f"/curation/v1/staged-results/{row['id']}/match",
        json={"new_athlete": {"given_name_en": "Farida", "family_name_en": "Kamal", "gender": "f"}},
        headers=curator,
    )
    curator_verifies = client.post(
        f"/curation/v1/staged-results/{row['id']}/verify", headers=curator
    )
    verified = client.post(f"/curation/v1/staged-results/{row['id']}/verify", headers=editor)
    published = client.post(
        "/curation/v1/publications", json={"staged_result_ids": [row["id"]]}, headers=editor
    )

    result_id = published.json()["items"][0]["result_id"]
    corrected = client.post(
        f"/curation/v1/results/{result_id}/corrections",
        json={"rank": 2, "payload": {"placement_round": "F"}, "reason": "lost the final"},
        headers=editor,
    )
    retracted = client.post(
        f"/curation/v1/results/{corrected.json()['id']}/retraction",
        json={"reason": "event annulled"},
        headers=editor,
    )

    assert matched.status_code == 200, matched.text
    assert curator_verifies.status_code == 403  # curators can't verify
    assert verified.status_code == 200, verified.text
    assert published.json()["published"] == 1, published.text
    assert corrected.status_code == 201, corrected.text
    assert retracted.json()["status"] == "retracted", retracted.text
    assert asyncio.run(_result_events(database_url)) == [
        "result.published.v1",
        "result.corrected.v1",
        "result.retracted.v1",
    ]
