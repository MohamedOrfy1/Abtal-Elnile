"""Browser sessions for the curator console (build step 12), kept server-side in Redis.

The browser holds only a random session ID in an HttpOnly cookie. Everything else (the Keycloak
tokens, the CSRF token) stays here, so a stolen page or a script can't read a token. Redis is a
cache (infra plan): losing it signs curators out, nothing more.

Keys hold a SHA-256 of the session ID, not the ID itself, so a Redis dump or ``KEYS *`` doesn't
hand out working cookies. A sign-in in progress (the PKCE verifier, where to go next) is kept for
a few minutes under its ``state`` and can be taken once.
"""

import hashlib
import json
import secrets
from dataclasses import asdict, dataclass
from typing import Protocol, Self

from redis.asyncio import Redis

SESSION_PREFIX = "abtal:console:session:"
PENDING_PREFIX = "abtal:console:sign-in:"
PENDING_TTL_S = 600  # time to type a password (and a TOTP code) at Keycloak


@dataclass(frozen=True)
class BrowserSession:
    subject: str  # Keycloak's ``sub``
    username: str | None
    access_token: str
    access_expires_at: float  # epoch seconds
    refresh_token: str | None
    id_token: str | None  # for Keycloak's logout (id_token_hint)
    csrf_token: str

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | bytes) -> Self:
        return cls(**json.loads(raw))


@dataclass(frozen=True)
class PendingSignIn:
    code_verifier: str
    next_path: str

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str | bytes) -> Self:
        return cls(**json.loads(raw))


def new_token() -> str:
    """A random, URL-safe token: session IDs, CSRF tokens, OAuth ``state``."""
    return secrets.token_urlsafe(32)


def _key(prefix: str, token: str) -> str:
    return prefix + hashlib.sha256(token.encode()).hexdigest()


class SessionStore(Protocol):
    async def load(self, session_id: str) -> BrowserSession | None: ...
    async def save(self, session_id: str, session: BrowserSession, ttl_s: int) -> None: ...
    async def delete(self, session_id: str) -> None: ...
    async def save_pending(self, state: str, pending: PendingSignIn) -> None: ...
    async def take_pending(self, state: str) -> PendingSignIn | None: ...
    async def ping(self) -> None: ...
    async def close(self) -> None: ...


class RedisSessionStore:
    def __init__(self, redis: Redis) -> None:
        self._redis = redis

    @classmethod
    def from_url(cls, url: str) -> Self:
        return cls(Redis.from_url(url, socket_timeout=2, socket_connect_timeout=2))

    async def load(self, session_id: str) -> BrowserSession | None:
        raw = await self._redis.get(_key(SESSION_PREFIX, session_id))
        return BrowserSession.from_json(raw) if raw is not None else None

    async def save(self, session_id: str, session: BrowserSession, ttl_s: int) -> None:
        await self._redis.set(_key(SESSION_PREFIX, session_id), session.to_json(), ex=ttl_s)

    async def delete(self, session_id: str) -> None:
        await self._redis.delete(_key(SESSION_PREFIX, session_id))

    async def save_pending(self, state: str, pending: PendingSignIn) -> None:
        await self._redis.set(_key(PENDING_PREFIX, state), pending.to_json(), ex=PENDING_TTL_S)

    async def take_pending(self, state: str) -> PendingSignIn | None:
        raw = await self._redis.getdel(_key(PENDING_PREFIX, state))  # once only: no replays
        return PendingSignIn.from_json(raw) if raw is not None else None

    async def ping(self) -> None:
        await self._redis.ping()

    async def close(self) -> None:
        await self._redis.aclose()


class MemorySessionStore:
    """The same store in a dict, for unit tests and for running without Redis."""

    def __init__(self) -> None:
        self.sessions: dict[str, str] = {}
        self.pending: dict[str, str] = {}

    async def load(self, session_id: str) -> BrowserSession | None:
        raw = self.sessions.get(_key(SESSION_PREFIX, session_id))
        return BrowserSession.from_json(raw) if raw is not None else None

    async def save(self, session_id: str, session: BrowserSession, ttl_s: int) -> None:
        self.sessions[_key(SESSION_PREFIX, session_id)] = session.to_json()

    async def delete(self, session_id: str) -> None:
        self.sessions.pop(_key(SESSION_PREFIX, session_id), None)

    async def save_pending(self, state: str, pending: PendingSignIn) -> None:
        self.pending[_key(PENDING_PREFIX, state)] = pending.to_json()

    async def take_pending(self, state: str) -> PendingSignIn | None:
        raw = self.pending.pop(_key(PENDING_PREFIX, state), None)
        return PendingSignIn.from_json(raw) if raw is not None else None

    async def ping(self) -> None:
        return None

    async def close(self) -> None:
        return None
