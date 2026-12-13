"""The console's side of Keycloak sign-in (ADR-010): authorization code flow with PKCE.

The app is a confidential client (``abtal-web``): the browser is sent to Keycloak with a ``state``
and a PKCE challenge, comes back with a one-time code, and the app swaps that code (with its
client secret and the PKCE verifier) for tokens over a back channel. The access token is then
checked by the same ``TokenVerifier`` as the API's bearer tokens, so the console and the API
trust exactly the same tokens.
"""

import base64
import hashlib
import secrets
import time
from dataclasses import dataclass
from typing import Any, Self
from urllib.parse import urlencode

import httpx2

TOKEN_TIMEOUT_S = 10


class OidcError(Exception):
    """Keycloak refused a code or refresh token, or couldn't be reached."""


@dataclass(frozen=True)
class TokenSet:
    access_token: str
    expires_at: float  # epoch seconds
    refresh_token: str | None
    id_token: str | None

    @classmethod
    def from_response(cls, body: dict[str, Any], now: float) -> Self:
        try:
            return cls(
                access_token=str(body["access_token"]),
                expires_at=now + float(body.get("expires_in", 60)),
                refresh_token=body.get("refresh_token"),
                id_token=body.get("id_token"),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise OidcError("the token response has no usable access token") from exc


def pkce_pair() -> tuple[str, str]:
    """A PKCE code verifier and its S256 challenge (RFC 7636)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class OidcClient:
    def __init__(
        self,
        *,
        issuer: str,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        http: httpx2.AsyncClient,
    ) -> None:
        self.issuer = issuer.rstrip("/")
        self.client_id = client_id
        self._client_secret = client_secret
        self.redirect_uri = redirect_uri
        self._http = http

    @property
    def _endpoint(self) -> str:
        return f"{self.issuer}/protocol/openid-connect"

    def authorization_url(self, *, state: str, code_challenge: str) -> str:
        query = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "scope": "openid",
            "state": state,
            "code_challenge": code_challenge,
            "code_challenge_method": "S256",
        }
        return f"{self._endpoint}/auth?{urlencode(query)}"

    def logout_url(self, *, id_token: str | None, after: str) -> str:
        query = {"client_id": self.client_id, "post_logout_redirect_uri": after}
        if id_token:
            query["id_token_hint"] = id_token
        return f"{self._endpoint}/logout?{urlencode(query)}"

    async def exchange_code(self, code: str, code_verifier: str) -> TokenSet:
        return await self._token(
            {
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": self.redirect_uri,
                "code_verifier": code_verifier,
            }
        )

    async def refresh(self, refresh_token: str) -> TokenSet:
        return await self._token({"grant_type": "refresh_token", "refresh_token": refresh_token})

    async def _token(self, form: dict[str, str]) -> TokenSet:
        now = time.time()
        try:
            response = await self._http.post(
                f"{self._endpoint}/token",
                data=form | {"client_id": self.client_id, "client_secret": self._client_secret},
                timeout=TOKEN_TIMEOUT_S,
            )
        except httpx2.HTTPError as exc:
            raise OidcError(f"Keycloak is unreachable: {type(exc).__name__}") from exc
        if response.status_code != httpx2.codes.OK:
            # Keycloak's error code only ("invalid_grant"): its description may echo the request.
            error = _error_code(response)
            raise OidcError(f"Keycloak refused the token request ({error})")
        return TokenSet.from_response(response.json(), now)


def _error_code(response: httpx2.Response) -> str:
    try:
        return str(response.json().get("error", response.status_code))
    except ValueError:
        return str(response.status_code)
