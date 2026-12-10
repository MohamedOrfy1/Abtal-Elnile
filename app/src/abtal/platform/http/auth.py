"""The ``Authorization: Bearer`` header as a FastAPI dependency: ``CurrentPrincipal``.

A route that declares ``principal: CurrentPrincipal`` only runs for a valid token; otherwise the
caller gets a 401 problem with a ``WWW-Authenticate`` header saying why (RFC 6750). The token
verifier lives on ``app.state.token_verifier``, so tests can swap in their own keys.
"""

from typing import Annotated

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from abtal.platform.auth import InvalidTokenError, KeysUnavailableError, Principal, TokenVerifier

_bearer = HTTPBearer(
    auto_error=False,
    scheme_name="keycloak",
    description="A Keycloak access token for the audience abtal-api (ADR-010).",
)


async def authenticated(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None:
        raise HTTPException(
            401,
            "Sign in through Keycloak and send the access token as a Bearer token.",
            headers={"WWW-Authenticate": 'Bearer realm="abtal"'},
        )
    verifier: TokenVerifier = request.app.state.token_verifier
    try:
        return await verifier.verify(credentials.credentials)
    except InvalidTokenError as exc:
        raise HTTPException(
            401,
            f"The access token was refused: {exc}.",
            headers={"WWW-Authenticate": 'Bearer realm="abtal", error="invalid_token"'},
        ) from exc
    except KeysUnavailableError as exc:
        raise HTTPException(503, "Sign-in keys are unavailable; try again shortly.") from exc


CurrentPrincipal = Annotated[Principal, Depends(authenticated)]
