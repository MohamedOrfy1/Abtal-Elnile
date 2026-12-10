"""A stand-in for Keycloak in tests: its own RSA key, tokens signed with it, and a verifier that
trusts it. Tokens look like the local realm's (issuer, audience ``abtal-api``, realm roles)."""

import json
import time
from collections.abc import Iterable
from typing import Any

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from abtal.platform.auth import TokenVerifier

ISSUER = "http://localhost:8080/realms/abtal"
AUDIENCE = "abtal-api"


class TestIssuer:
    __test__ = False  # not a test class, despite the name

    def __init__(self, kid: str = "test-key") -> None:
        self.kid = kid
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key()))
        self.jwk = jwt.PyJWK({**public_jwk, "kid": kid, "alg": "RS256", "use": "sig"})

    def token(
        self,
        subject: str,
        roles: Iterable[str] = ("curator",),
        *,
        username: str | None = None,
        lifetime_s: int = 300,
        **claims: Any,
    ) -> str:
        now = int(time.time())
        payload = {
            "iss": ISSUER,
            "aud": AUDIENCE,
            "sub": subject,
            "iat": now,
            "exp": now + lifetime_s,
            "preferred_username": username or subject,
            "realm_access": {"roles": list(roles)},
        } | claims
        return jwt.encode(payload, self.private_key, algorithm="RS256", headers={"kid": self.kid})

    def verifier(self) -> TokenVerifier:
        async def keys(_token: str) -> jwt.PyJWK:
            return self.jwk

        return TokenVerifier(issuer=ISSUER, audience=AUDIENCE, keys=keys)
