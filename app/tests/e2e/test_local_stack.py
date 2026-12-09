"""Smoke tests for the local stack in compose.yaml (build step 2).

They check that each service answers on its published port with the local credentials, and
that the Keycloak realm carries the roles and client settings the app relies on (ADR-010).
Run with `just e2e`, which starts the stack first. Ports follow the same ABTAL_*_PORT
overrides as compose.yaml (see .env.example).
"""

import base64
import json
import os
import socket
import struct
from collections.abc import Iterator
from typing import Any

import httpx2
import pytest

pytestmark = pytest.mark.e2e

HOST = "127.0.0.1"
REALM = "abtal"
API_AUDIENCE = "abtal-api"


def _port(service: str, default: int) -> int:
    return int(os.environ.get(f"ABTAL_{service}_PORT", default))


def _url(service: str, default_port: int) -> str:
    return f"http://localhost:{_port(service, default_port)}"


KEYCLOAK = _url("KEYCLOAK", 8080)
MEILISEARCH = _url("MEILISEARCH", 7700)
RABBITMQ_UI = _url("RABBITMQ_UI", 15672)


@pytest.fixture(scope="module")
def http() -> Iterator[httpx2.Client]:
    with httpx2.Client(timeout=10) as client:
        yield client


def _jwt_claims(token: str) -> dict[str, Any]:
    """Decode a JWT's payload without verifying it: Keycloak issued it to us just now."""
    payload = token.split(".")[1]
    padded = payload + "=" * (-len(payload) % 4)
    claims: dict[str, Any] = json.loads(base64.urlsafe_b64decode(padded))
    return claims


# ---------------------------------------------------------------- Postgres and Redis (raw TCP)


def test_postgres_answers_on_its_port() -> None:
    # An SSLRequest (length 8, code 80877103) gets a one-byte answer from any Postgres server:
    # 'N' (no TLS, as in the image's default config) or 'S'. Real queries arrive with step 4.
    with socket.create_connection((HOST, _port("POSTGRES", 5432)), timeout=5) as conn:
        conn.sendall(struct.pack("!ii", 8, 80877103))
        assert conn.recv(1) in {b"N", b"S"}


def test_redis_answers_ping() -> None:
    with socket.create_connection((HOST, _port("REDIS", 6379)), timeout=5) as conn:
        conn.sendall(b"PING\r\n")
        assert conn.recv(16) == b"+PONG\r\n"


# ---------------------------------------------------------------- RabbitMQ


def test_rabbitmq_has_the_abtal_vhost_and_no_alarms(http: httpx2.Client) -> None:
    auth = ("abtal", "abtal")

    vhost = http.get(f"{RABBITMQ_UI}/api/vhosts/abtal", auth=auth)
    alarms = http.get(f"{RABBITMQ_UI}/api/health/checks/alarms", auth=auth)

    assert vhost.status_code == 200
    assert alarms.json() == {"status": "ok"}


def test_rabbitmq_amqp_port_is_open() -> None:
    with socket.create_connection((HOST, _port("RABBITMQ", 5672)), timeout=5):
        pass


# ---------------------------------------------------------------- Meilisearch


def test_meilisearch_is_available(http: httpx2.Client) -> None:
    assert http.get(f"{MEILISEARCH}/health").json() == {"status": "available"}


def test_meilisearch_requires_the_master_key(http: httpx2.Client) -> None:
    anonymous = http.get(f"{MEILISEARCH}/keys")
    with_key = http.get(
        f"{MEILISEARCH}/keys", headers={"Authorization": "Bearer abtal-local-master-key"}
    )

    assert anonymous.status_code == 401
    assert with_key.status_code == 200


# ---------------------------------------------------------------- Keycloak


def test_keycloak_publishes_the_realm_discovery_document(http: httpx2.Client) -> None:
    response = http.get(f"{KEYCLOAK}/realms/{REALM}/.well-known/openid-configuration")

    assert response.status_code == 200
    discovery = response.json()
    assert discovery["issuer"] == f"{KEYCLOAK}/realms/{REALM}"
    assert "S256" in discovery["code_challenge_methods_supported"]


@pytest.mark.parametrize(
    ("username", "expected_roles"),
    [
        pytest.param("curator", {"curator"}, id="curator"),
        # editor is a composite role: editors can do everything curators can (API contracts).
        pytest.param("editor", {"editor", "curator"}, id="editor"),
    ],
)
def test_keycloak_tokens_carry_exactly_the_app_roles_and_api_audience(
    http: httpx2.Client, username: str, expected_roles: set[str]
) -> None:
    response = http.post(
        f"{KEYCLOAK}/realms/{REALM}/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "abtal-dev",
            "username": username,
            "password": username,  # local users' passwords equal their usernames
        },
    )

    assert response.status_code == 200, response.text
    claims = _jwt_claims(response.json()["access_token"])
    roles = set(claims["realm_access"]["roles"])
    audience = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    # Clients have full scope off, so default roles (offline_access, ...) stay out of the token.
    assert roles == expected_roles
    assert API_AUDIENCE in audience
    assert claims["iss"] == f"{KEYCLOAK}/realms/{REALM}"


def test_keycloak_web_client_rejects_sign_in_without_pkce(http: httpx2.Client) -> None:
    redirect_uri = "http://localhost:8000/auth/callback"

    response = http.get(
        f"{KEYCLOAK}/realms/{REALM}/protocol/openid-connect/auth",
        params={
            "client_id": "abtal-web",
            "response_type": "code",
            "scope": "openid",
            "redirect_uri": redirect_uri,
        },
    )

    # Keycloak sends the browser back to the app with an OAuth error instead of a login page.
    assert response.status_code == 302
    location = response.headers["location"]
    assert location.startswith(redirect_uri)
    assert "error=invalid_request" in location
    assert "code_challenge" in location
