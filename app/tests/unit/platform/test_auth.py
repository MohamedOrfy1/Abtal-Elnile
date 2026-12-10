"""Checking Keycloak access tokens (ADR-010): only our issuer's signed, unexpired tokens for the
API audience get through, and only the realm roles the app knows count."""

import jwt
import pytest

from abtal.platform.auth import (
    InvalidTokenError,
    KeysUnavailableError,
    Principal,
    Role,
    TokenVerifier,
)
from tests.tokens import AUDIENCE, ISSUER, TestIssuer

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

KEYCLOAK = TestIssuer()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def test_a_valid_token_gives_the_subject_and_known_roles() -> None:
    token = KEYCLOAK.token("kc-1", ["editor", "curator", "offline_access"], username="mona")

    principal = await KEYCLOAK.verifier().verify(token)

    assert principal == Principal("kc-1", "mona", frozenset({Role.EDITOR, Role.CURATOR}))


def test_editors_can_do_what_curators_can() -> None:
    editor = Principal("kc-1", None, frozenset({Role.EDITOR}))
    curator = Principal("kc-2", None, frozenset({Role.CURATOR}))

    assert editor.has(Role.CURATOR)
    assert not curator.has(Role.EDITOR)
    assert editor.acting_as(Role.EDITOR).model_dump() == {
        "type": "user",
        "id": "kc-1",
        "role": "editor",
    }


@pytest.mark.parametrize(
    ("claims", "reason"),
    [
        pytest.param({"lifetime_s": -120}, "expired", id="expired"),
        pytest.param({"aud": "abtal-web"}, "audience", id="wrong-audience"),
        pytest.param({"iss": "https://evil.example/realms/abtal"}, "issuer", id="wrong-issuer"),
    ],
)
async def test_tokens_for_someone_else_or_out_of_date_are_refused(
    claims: dict[str, object], reason: str
) -> None:
    token = KEYCLOAK.token("kc-1", **claims)  # type: ignore[arg-type]

    with pytest.raises(InvalidTokenError, match=rf"(?i){reason}"):
        await KEYCLOAK.verifier().verify(token)


async def test_a_token_signed_by_another_key_is_refused() -> None:
    impostor = TestIssuer(kid=KEYCLOAK.kid)

    with pytest.raises(InvalidTokenError, match=r"(?i)signature"):
        await KEYCLOAK.verifier().verify(impostor.token("kc-1", ["editor"]))


async def test_a_shared_secret_token_is_refused() -> None:
    # Algorithm confusion: an HS256 token "signed" with something public must never pass.
    token = jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": "x"}, "secret" * 6, "HS256")

    with pytest.raises(InvalidTokenError):
        await KEYCLOAK.verifier().verify(token)


async def test_a_token_without_a_subject_is_refused() -> None:
    claims = {"iss": ISSUER, "aud": AUDIENCE, "iat": 1, "exp": 4_000_000_000}
    token = jwt.encode(claims, KEYCLOAK.private_key, "RS256", headers={"kid": KEYCLOAK.kid})

    with pytest.raises(InvalidTokenError, match="sub"):
        await KEYCLOAK.verifier().verify(token)


async def test_unreachable_keys_are_not_the_callers_fault() -> None:
    async def down(_token: str) -> jwt.PyJWK:
        raise jwt.PyJWKClientConnectionError("connection refused")

    verifier = TokenVerifier(issuer=ISSUER, audience=AUDIENCE, keys=down)

    with pytest.raises(KeysUnavailableError):
        await verifier.verify(KEYCLOAK.token("kc-1"))


async def test_an_unknown_key_id_is_refused() -> None:
    async def no_such_key(_token: str) -> jwt.PyJWK:
        raise jwt.PyJWKClientError("Unable to find a signing key that matches")

    verifier = TokenVerifier(issuer=ISSUER, audience=AUDIENCE, keys=no_such_key)

    with pytest.raises(InvalidTokenError, match="issuer"):
        await verifier.verify(KEYCLOAK.token("kc-1"))
