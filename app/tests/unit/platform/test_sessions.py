"""Console sessions, in memory here (Redis in the integration tests): one store, same rules."""

import pytest

from abtal.platform.sessions import (
    SESSION_PREFIX,
    BrowserSession,
    MemorySessionStore,
    PendingSignIn,
    new_token,
)

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

SESSION = BrowserSession(
    subject="kc-1",
    username="curator",
    access_token="at",
    access_expires_at=1.5,
    refresh_token="rt",
    id_token=None,
    csrf_token="csrf",
)


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_a_session_round_trips_and_can_be_deleted() -> None:
    store = MemorySessionStore()
    await store.save("sid", SESSION, ttl_s=60)

    assert await store.load("sid") == SESSION
    assert await store.load("other") is None

    await store.delete("sid")
    assert await store.load("sid") is None


async def test_the_store_never_holds_the_session_id_itself() -> None:
    store = MemorySessionStore()
    await store.save("the-cookie-value", SESSION, ttl_s=60)

    [key] = store.sessions
    assert key.startswith(SESSION_PREFIX)
    assert "the-cookie-value" not in key


async def test_a_pending_sign_in_can_be_taken_once() -> None:
    store = MemorySessionStore()
    await store.save_pending("state", PendingSignIn("verifier", "/console/queue"))

    assert await store.take_pending("state") == PendingSignIn("verifier", "/console/queue")
    assert await store.take_pending("state") is None


def test_tokens_are_random_and_url_safe() -> None:
    tokens = {new_token() for _ in range(50)}
    assert len(tokens) == 50
    assert all(len(t) >= 43 and t.replace("-", "").replace("_", "").isalnum() for t in tokens)
