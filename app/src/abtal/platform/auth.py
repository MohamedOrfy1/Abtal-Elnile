"""Curator sign-in (ADR-010): a Keycloak access token in, a ``Principal`` out.

The app never sees a password. Curators and editors sign in at Keycloak, which issues a signed JWT
access token; every curation request carries it as ``Authorization: Bearer <token>``. The app
checks the signature against Keycloak's published keys (JWKS), the issuer, the audience
(``abtal-api``) and the expiry, then reads the realm roles. What each role may do is decided by
the services, so every way in (HTTP, scripts, tests) gets the same rules.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Self

import anyio
import jwt

from abtal.platform.events import Actor

ALGORITHMS = ["RS256"]  # Keycloak's default realm key; never "none" or a shared secret
REQUIRED_CLAIMS = ["exp", "iat", "iss", "aud", "sub"]
JWKS_CACHE_S = 600


class Role(StrEnum):
    CURATOR = "curator"  # enters and imports, resolves athletes
    EDITOR = "editor"  # also verifies, publishes, corrects, retracts and merges


@dataclass(frozen=True)
class Principal:
    """Whoever sent the request, as the token says."""

    subject: str  # Keycloak's stable user ID (``sub``)
    username: str | None
    roles: frozenset[Role]

    def has(self, role: Role) -> bool:
        # Editors can do everything curators can (API contracts), even if a token lists only one.
        return role in self.roles or (role is Role.CURATOR and Role.EDITOR in self.roles)

    def acting_as(self, role: Role) -> Actor:
        """The actor recorded on events and in the audit log for an action done in ``role``."""
        return Actor(type="user", id=self.subject, role=role.value)


class InvalidTokenError(Exception):
    """The token is missing a claim, expired, for someone else, or not signed by our issuer."""


class KeysUnavailableError(Exception):
    """The issuer's signing keys could not be fetched (Keycloak down or unreachable)."""


type KeyResolver = Callable[[str], Awaitable[jwt.PyJWK]]
"""Finds the public key that should have signed a token (by its ``kid`` header)."""


class TokenVerifier:
    def __init__(
        self, *, issuer: str, audience: str, keys: KeyResolver, leeway_s: float = 30
    ) -> None:
        self.issuer = issuer
        self.audience = audience
        self._keys = keys
        self._leeway_s = leeway_s  # clock skew between Keycloak and us

    @classmethod
    def from_jwks(cls, *, issuer: str, audience: str, jwks_url: str) -> Self:
        """Keys from the issuer's JWKS endpoint, cached; an unknown ``kid`` refetches them."""
        client = jwt.PyJWKClient(jwks_url, cache_keys=True, lifespan=JWKS_CACHE_S, timeout=5)

        async def resolve(token: str) -> jwt.PyJWK:
            # PyJWKClient blocks on HTTP; a worker thread keeps the event loop free.
            return await anyio.to_thread.run_sync(client.get_signing_key_from_jwt, token)

        return cls(issuer=issuer, audience=audience, keys=resolve)

    async def verify(self, token: str) -> Principal:
        try:
            key = await self._keys(token)
            claims: dict[str, Any] = jwt.decode(
                token,
                key,
                algorithms=ALGORITHMS,
                audience=self.audience,
                issuer=self.issuer,
                leeway=self._leeway_s,
                options={"require": REQUIRED_CLAIMS},
            )
        except jwt.PyJWKClientConnectionError as exc:
            raise KeysUnavailableError(str(exc)) from exc
        except jwt.PyJWKClientError as exc:
            raise InvalidTokenError("not signed by a key of our issuer") from exc
        except jwt.InvalidTokenError as exc:
            raise InvalidTokenError(str(exc)) from exc
        return Principal(
            subject=str(claims["sub"]),
            username=claims.get("preferred_username"),
            roles=_roles(claims),
        )


def _roles(claims: dict[str, Any]) -> frozenset[Role]:
    """Realm roles we know; any others (offline_access...) mean nothing to the app."""
    granted = (claims.get("realm_access") or {}).get("roles") or []
    known = {role.value for role in Role}
    return frozenset(Role(name) for name in granted if name in known)
