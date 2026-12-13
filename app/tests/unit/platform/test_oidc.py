"""The console's Keycloak client against a fake token endpoint: what it sends, what it keeps."""

import base64
import hashlib
import json
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest

from abtal.platform.oidc import OidcClient, OidcError, pkce_pair

pytestmark = [pytest.mark.unit, pytest.mark.anyio]

ISSUER = "http://keycloak.test/realms/abtal"
TOKEN_URL = f"{ISSUER}/protocol/openid-connect/token"


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def client(handler: httpx2.MockTransport | None = None) -> OidcClient:
    transport = handler or httpx2.MockTransport(lambda _r: httpx2.Response(500))
    return OidcClient(
        issuer=ISSUER + "/",
        client_id="abtal-web",
        client_secret="s3cret",
        redirect_uri="http://app.test/console/auth/callback",
        http=httpx2.AsyncClient(transport=transport),
    )


def test_pkce_challenge_is_the_s256_of_the_verifier() -> None:
    verifier, challenge = pkce_pair()
    digest = hashlib.sha256(verifier.encode()).digest()
    assert challenge == base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    assert 43 <= len(verifier) <= 128  # RFC 7636
    assert pkce_pair()[0] != verifier


def test_the_authorization_url_asks_for_a_code_with_pkce() -> None:
    url = urlsplit(client().authorization_url(state="st", code_challenge="ch"))
    query = {k: v[0] for k, v in parse_qs(url.query).items()}

    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/protocol/openid-connect/auth"
    assert query == {
        "response_type": "code",
        "client_id": "abtal-web",
        "redirect_uri": "http://app.test/console/auth/callback",
        "scope": "openid",
        "state": "st",
        "code_challenge": "ch",
        "code_challenge_method": "S256",
    }


def test_logout_url_names_the_session_and_where_to_return() -> None:
    query = parse_qs(urlsplit(client().logout_url(id_token="idt", after="http://a/x")).query)
    assert query == {
        "client_id": ["abtal-web"],
        "post_logout_redirect_uri": ["http://a/x"],
        "id_token_hint": ["idt"],
    }
    assert "id_token_hint" not in client().logout_url(id_token=None, after="http://a/x")


async def test_a_code_is_swapped_with_the_secret_and_the_verifier() -> None:
    seen: dict[str, list[str]] = {}

    def token_endpoint(request: httpx2.Request) -> httpx2.Response:
        assert str(request.url) == TOKEN_URL
        seen.update(parse_qs(request.content.decode()))
        body = {"access_token": "at", "expires_in": 300, "refresh_token": "rt", "id_token": "it"}
        return httpx2.Response(200, json=body)

    tokens = await client(httpx2.MockTransport(token_endpoint)).exchange_code("the-code", "ver")

    assert seen == {
        "grant_type": ["authorization_code"],
        "code": ["the-code"],
        "redirect_uri": ["http://app.test/console/auth/callback"],
        "code_verifier": ["ver"],
        "client_id": ["abtal-web"],
        "client_secret": ["s3cret"],
    }
    assert (tokens.access_token, tokens.refresh_token, tokens.id_token) == ("at", "rt", "it")
    assert tokens.expires_at > 0


async def test_refresh_sends_the_refresh_token() -> None:
    def token_endpoint(request: httpx2.Request) -> httpx2.Response:
        form = parse_qs(request.content.decode())
        assert form["grant_type"] == ["refresh_token"]
        assert form["refresh_token"] == ["rt"]
        return httpx2.Response(200, json={"access_token": "at2", "expires_in": 60})

    tokens = await client(httpx2.MockTransport(token_endpoint)).refresh("rt")

    assert (tokens.access_token, tokens.refresh_token) == ("at2", None)


async def test_a_refusal_names_keycloaks_error_code_only() -> None:
    body = {"error": "invalid_grant", "error_description": "Code not valid: the-secret-code"}
    refuse = httpx2.MockTransport(lambda _r: httpx2.Response(400, json=body))

    with pytest.raises(OidcError) as raised:
        await client(refuse).exchange_code("the-secret-code", "ver")

    assert "invalid_grant" in str(raised.value)
    assert "the-secret-code" not in str(raised.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(502, text="<html>bad gateway</html>"),
        httpx2.Response(200, content=json.dumps({"token_type": "Bearer"}).encode()),
    ],
)
async def test_unusable_answers_are_errors(response: httpx2.Response) -> None:
    with pytest.raises(OidcError):
        await client(httpx2.MockTransport(lambda _r: response)).refresh("rt")


async def test_an_unreachable_keycloak_is_an_error() -> None:
    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with pytest.raises(OidcError, match="unreachable"):
        await client(httpx2.MockTransport(down)).refresh("rt")
