"""Server-rendered pages (ADR-004): Jinja2 templates enhanced with HTMX, no frontend build.

The curator console lives under ``/console`` (build step 12); the public site everywhere the APIs
don't (``/``, ``/athletes``, ``/competitions``, ``/rankings``, ``/records``; build step 14).
Styles follow ``docs/design-system.md``; HTMX is vendored in ``static/`` (2.0.4, verified against
its npm tarball), so pages load no third-party script. Fonts come from Google Fonts, as the
design system says.
"""

from pathlib import Path

from fastapi import FastAPI, Request, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from abtal.web.console import (
    ConsoleRefusedError,
    SignInRequiredError,
    refused_page,
    sign_in_redirect,
)
from abtal.web.routes import router
from abtal.web.site import router as site_router

STATIC_DIR = Path(__file__).parent / "static"

CONTENT_SECURITY_POLICY = "; ".join(
    (
        "default-src 'self'",
        "script-src 'self'",
        "style-src 'self' https://fonts.googleapis.com",
        "font-src https://fonts.gstatic.com",
        "img-src 'self'",
        "form-action 'self' http: https:",  # sign-out continues to Keycloak's logout page
        "frame-ancestors 'none'",
        "base-uri 'none'",
        "object-src 'none'",
    )
)
SECURITY_HEADERS = (
    (b"content-security-policy", CONTENT_SECURITY_POLICY.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"same-origin"),
    (b"x-frame-options", b"DENY"),
)


API_PREFIXES = ("/v1", "/curation", "/health", "/docs", "/redoc", "/openapi.json")


class WebHeadersMiddleware:
    """Security headers on every page (console and public site); no caching of curators' pages.
    The JSON APIs keep their own headers."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path: str = scope.get("path", "")
        if scope["type"] != "http" or path.startswith(API_PREFIXES):
            await self.app(scope, receive, send)
            return
        private = path.startswith("/console") and not path.startswith("/console/static/")

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.extend(SECURITY_HEADERS)
                if private:
                    headers.append((b"cache-control", b"no-store"))
                message["headers"] = headers
            await send(message)

        await self.app(scope, receive, with_headers)


async def _sign_in_required(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, SignInRequiredError)  # noqa: S101  (registered for this type only)
    return sign_in_redirect(request, exc)


async def _refused(request: Request, exc: Exception) -> Response:
    assert isinstance(exc, ConsoleRefusedError)  # noqa: S101
    return refused_page(request, exc)


def install_web(app: FastAPI) -> None:
    """Mount the console, the public site, their static files, error pages and headers."""
    app.include_router(router)
    app.include_router(site_router)
    app.mount("/console/static", StaticFiles(directory=STATIC_DIR), name="console-static")
    app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")
    app.add_exception_handler(SignInRequiredError, _sign_in_required)
    app.add_exception_handler(ConsoleRefusedError, _refused)
    app.add_middleware(WebHeadersMiddleware)
