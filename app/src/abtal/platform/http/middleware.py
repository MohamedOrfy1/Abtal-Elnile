"""Per-request plumbing: the ``X-Trace-Id`` response header and one structured access log line.

Runs inside the OpenTelemetry server span, so both carry the request's trace ID (API contracts:
"every response carries X-Trace-Id"). Paths in ``quiet_paths`` (health probes) are not logged.
"""

import time
from collections.abc import Collection

import structlog
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from abtal.platform.http.problems import TRACE_ID_HEADER
from abtal.platform.telemetry import current_trace_id

logger = structlog.get_logger(__name__)


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, quiet_paths: Collection[str] = ()) -> None:
        self.app = app
        self.quiet_paths = frozenset(quiet_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        trace_id = current_trace_id()
        started = time.perf_counter()
        status = 500  # if the app raises before responding, the server error handler sends 500

        async def send_with_trace_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                if trace_id and TRACE_ID_HEADER not in headers:
                    headers.append(TRACE_ID_HEADER, trace_id)
            await send(message)

        try:
            await self.app(scope, receive, send_with_trace_id)
        finally:
            if scope["path"] not in self.quiet_paths:
                logger.info(
                    "http.request",
                    method=scope["method"],
                    path=scope["path"],
                    status=status,
                    duration_ms=round((time.perf_counter() - started) * 1000, 1),
                )
