"""Who is using the console, in which language, and whether their request may go ahead.

Every console page depends on ``console_context``. It reads the session cookie, loads the session
from the store, refreshes the access token when it is about to expire, verifies it with the same
``TokenVerifier`` as the API, and requires the curator role (editors have it too). POSTs must also
carry the session's CSRF token, as the ``X-CSRF-Token`` header (HTMX, set once on ``<body>``) or a
``csrf_token`` form field (plain forms). The session cookie is ``SameSite=Lax`` as well, so a
cross-site form can't even send it.
"""

import hmac
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Annotated
from urllib.parse import urlencode

import structlog
from fastapi import Depends, Request, Response
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from abtal.platform.auth import (
    InvalidTokenError,
    KeysUnavailableError,
    Principal,
    Role,
    TokenVerifier,
)
from abtal.platform.db import Database
from abtal.platform.oidc import OidcClient, OidcError
from abtal.platform.sessions import BrowserSession, SessionStore
from abtal.platform.settings import Environment, Settings
from abtal.sports.registry import PluginRegistry
from abtal.web.i18n import Translator, parse_lang

logger = structlog.get_logger(__name__)

SESSION_COOKIE = "abtal_console"
LANG_COOKIE = "abtal_lang"
CSRF_HEADER = "X-CSRF-Token"
CSRF_FIELD = "csrf_token"
REFRESH_MARGIN_S = 30  # refresh a token this close to expiry, so it doesn't expire mid-request
HOME = "/console/queue"

TEMPLATES = Jinja2Templates(directory=Path(__file__).parent / "templates")
TEMPLATES.env.trim_blocks = True
TEMPLATES.env.lstrip_blocks = True


class SignInRequiredError(Exception):
    """No usable session: send the browser to Keycloak, then back to ``next_path``."""

    def __init__(self, next_path: str) -> None:
        self.next_path = next_path


class ConsoleRefusedError(Exception):
    """The request can't go ahead (no curator role, a stale CSRF token, Keycloak down)."""

    def __init__(self, status_code: int, message_key: str) -> None:
        self.status_code = status_code
        self.message_key = message_key


def translator(request: Request) -> Translator:
    return Translator(parse_lang(request.cookies.get(LANG_COOKIE)))


def is_htmx(request: Request) -> bool:
    return request.headers.get("HX-Request") == "true"


def safe_next(path: str | None) -> str:
    """Only our own console pages: never another site (``//evil.example``) or a scheme."""
    if path and path.startswith("/console") and not path.startswith("//") and "\\" not in path:
        return path
    return HOME


def store_of(request: Request) -> SessionStore:
    store: SessionStore = request.app.state.session_store
    return store


def oidc_of(request: Request) -> OidcClient:
    client: OidcClient = request.app.state.oidc
    return client


def settings_of(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


def set_session_cookie(response: Response, settings: Settings, session_id: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        session_id,
        max_age=settings.session_ttl_s,
        path="/console",
        httponly=True,
        secure=settings.environment is Environment.PRODUCTION,
        samesite="lax",
    )


def render(
    request: Request,
    name: str,
    *,
    t: Translator,
    status_code: int = 200,
    **context: object,
) -> HTMLResponse:
    response = TEMPLATES.TemplateResponse(
        request, name, {"t": t, **context}, status_code=status_code
    )
    response.headers["Vary"] = "HX-Request, Cookie"
    return response


@dataclass(frozen=True)
class Console:
    """A signed-in curator's request: what every console page needs."""

    request: Request
    t: Translator
    principal: Principal
    session: BrowserSession
    database: Database
    plugins: PluginRegistry
    settings: Settings

    @property
    def is_editor(self) -> bool:
        return self.principal.has(Role.EDITOR)

    def render(self, name: str, *, status_code: int = 200, **context: object) -> HTMLResponse:
        return render(
            self.request,
            name,
            t=self.t,
            status_code=status_code,
            console=self,
            csrf_token=self.session.csrf_token,
            **context,
        )


async def console_context(request: Request) -> Console:
    settings = settings_of(request)
    store = store_of(request)
    next_path = request.url.path if request.method == "GET" else HOME
    if request.method == "GET" and request.url.query:
        next_path += f"?{request.url.query}"
    session_id = request.cookies.get(SESSION_COOKIE)
    session = await store.load(session_id) if session_id else None
    if session_id is None or session is None:
        raise SignInRequiredError(next_path)

    if session.access_expires_at - REFRESH_MARGIN_S <= time.time():
        session = await _refreshed(request, session, session_id, next_path)

    verifier: TokenVerifier = request.app.state.token_verifier
    try:
        principal = await verifier.verify(session.access_token)
    except KeysUnavailableError as exc:
        logger.warning("console.keys_unavailable", error=str(exc))
        raise ConsoleRefusedError(503, "auth.failed") from exc
    except InvalidTokenError as exc:
        await store.delete(session_id)
        raise SignInRequiredError(next_path) from exc
    if not principal.has(Role.CURATOR):
        raise ConsoleRefusedError(403, "auth.no_role")

    if request.method not in ("GET", "HEAD") and not await _csrf_ok(request, session):
        raise ConsoleRefusedError(403, "auth.expired")

    await store.save(session_id, session, settings.session_ttl_s)  # a working day from now
    return Console(
        request=request,
        t=translator(request),
        principal=principal,
        session=session,
        database=request.app.state.database,
        plugins=request.app.state.plugins,
        settings=settings,
    )


async def _refreshed(
    request: Request, session: BrowserSession, session_id: str, next_path: str
) -> BrowserSession:
    store = store_of(request)
    if session.refresh_token is None:
        await store.delete(session_id)
        raise SignInRequiredError(next_path)
    try:
        tokens = await oidc_of(request).refresh(session.refresh_token)
    except OidcError as exc:  # Keycloak's session ended (signed out there, or idle too long)
        logger.info("console.refresh_failed", error=str(exc))
        await store.delete(session_id)
        raise SignInRequiredError(next_path) from exc
    return replace(
        session,
        access_token=tokens.access_token,
        access_expires_at=tokens.expires_at,
        refresh_token=tokens.refresh_token or session.refresh_token,
        id_token=tokens.id_token or session.id_token,
    )


async def _csrf_ok(request: Request, session: BrowserSession) -> bool:
    sent = request.headers.get(CSRF_HEADER)
    if sent is None:
        form = await request.form()  # cached by Starlette: the route still reads its fields
        value = form.get(CSRF_FIELD)
        sent = value if isinstance(value, str) else None
    return sent is not None and hmac.compare_digest(sent, session.csrf_token)


CurrentConsole = Annotated[Console, Depends(console_context)]


def sign_in_redirect(request: Request, error: SignInRequiredError) -> Response:
    target = f"/console/sign-in?{urlencode({'next': safe_next(error.next_path)})}"
    if is_htmx(request):
        # HTMX would swap a redirect's page into the target; this makes it navigate instead.
        return Response(status_code=200, headers={"HX-Redirect": target})
    return RedirectResponse(target, status_code=303)


def refused_page(request: Request, error: ConsoleRefusedError) -> Response:
    return render(
        request,
        "message.html",
        t=translator(request),
        status_code=error.status_code,
        message_key=error.message_key,
        show_sign_in=error.message_key != "auth.no_role",
    )
