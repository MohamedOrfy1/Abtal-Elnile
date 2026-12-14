"""Errors as RFC 9457 problem details (API contracts), carrying the request's ``trace_id``.

Domain errors raise ``ProblemError`` with their own ``type`` URI (``/problems/<slug>``) and title;
plain HTTP errors use ``about:blank`` with the status phrase as the title, as RFC 9457 recommends.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.exceptions import HTTPException as StarletteHTTPException

from abtal.platform.telemetry import current_trace_id

PROBLEM_JSON = "application/problem+json"
PROBLEM_TYPE_BASE = "https://abtal-elnile.example/problems/"
TRACE_ID_HEADER = "X-Trace-Id"

logger = structlog.get_logger(__name__)


class ValidationIssue(BaseModel):
    pointer: str
    detail: str


class Problem(BaseModel):
    type: str = "about:blank"
    title: str
    status: int
    detail: str | None = None
    instance: str | None = None
    trace_id: str | None = None
    errors: list[ValidationIssue] | None = None


class ProblemError(Exception):
    """A domain error with its own problem type, e.g. 403 ``self-verification``."""

    def __init__(
        self,
        status: int,
        slug: str,
        title: str,
        detail: str | None = None,
        errors: list[ValidationIssue] | None = None,
    ) -> None:
        super().__init__(detail or title)
        self.status = status
        self.type = PROBLEM_TYPE_BASE + slug
        self.title = title
        self.detail = detail
        self.errors = errors


def _phrase(status: int) -> str:
    try:
        return HTTPStatus(status).phrase
    except ValueError:
        return "Error"


def json_pointer(location: Sequence[int | str]) -> str:
    """Pydantic error location to a JSON pointer fragment: ("query", "limit") -> "#/query/limit"."""
    escaped = (str(part).replace("~", "~0").replace("/", "~1") for part in location)
    return "#/" + "/".join(escaped)


def problem_response(
    request: Request,
    status: int,
    *,
    detail: str | None = None,
    errors: list[ValidationIssue] | None = None,
    headers: Mapping[str, str] | None = None,
    type_: str = "about:blank",
    title: str | None = None,
) -> JSONResponse:
    trace_id = current_trace_id()
    problem = Problem(
        type=type_,
        title=title or _phrase(status),
        status=status,
        detail=detail,
        instance=request.url.path,
        trace_id=trace_id,
        errors=errors,
    )
    response_headers = dict(headers or {})
    if trace_id:
        # Set here too: 500s are sent from outside the middleware that normally adds it.
        response_headers[TRACE_ID_HEADER] = trace_id
    return JSONResponse(
        problem.model_dump(exclude_none=True),
        status_code=status,
        media_type=PROBLEM_JSON,
        headers=response_headers,
    )


async def _http_error(request: Request, exc: StarletteHTTPException) -> Response:
    status = exc.status_code
    # Typed as str by Starlette, but FastAPI's HTTPException accepts any JSON value.
    raw_detail: object = exc.detail
    detail = raw_detail if isinstance(raw_detail, str) and raw_detail != _phrase(status) else None
    return problem_response(request, status, detail=detail, headers=exc.headers)


async def _problem_error(request: Request, exc: ProblemError) -> Response:
    return problem_response(
        request, exc.status, detail=exc.detail, errors=exc.errors, type_=exc.type, title=exc.title
    )


async def _validation_error(request: Request, exc: RequestValidationError) -> Response:
    errors = [
        ValidationIssue(pointer=json_pointer(error["loc"]), detail=error["msg"])
        for error in exc.errors()
    ]
    return problem_response(
        request,
        HTTPStatus.UNPROCESSABLE_CONTENT,
        detail="The request has invalid parameters or body; see errors.",
        errors=errors,
    )


async def _unhandled_error(request: Request, exc: Exception) -> Response:
    # Logged here, inside the request span, so the log line carries the trace_id.
    logger.error("http.unhandled_exception", path=request.url.path, exc_info=exc)
    return problem_response(request, HTTPStatus.INTERNAL_SERVER_ERROR)


_Handler = Callable[[Request, Any], Awaitable[Response]]
_HANDLERS: tuple[tuple[type[Exception], _Handler], ...] = (
    (ProblemError, _problem_error),
    (StarletteHTTPException, _http_error),
    (RequestValidationError, _validation_error),
    (Exception, _unhandled_error),
)


def install_problem_handlers(app: FastAPI) -> None:
    for exc_type, handler in _HANDLERS:
        app.add_exception_handler(exc_type, handler)
