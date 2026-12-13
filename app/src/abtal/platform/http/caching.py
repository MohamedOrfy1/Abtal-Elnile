"""Edge-cacheable JSON (API contracts, "Caching"): an ``ETag`` on every public ``GET``, ``304`` for
a matching ``If-None-Match``, and ``Cache-Control: public, max-age, stale-while-revalidate`` so
Cloudflare and browsers can keep it. Workers purge the affected URLs on events (step 16).
"""

import hashlib
import json

from fastapi import Request, Response
from pydantic import BaseModel

JSON = "application/json"


def cached_json(
    request: Request,
    body: BaseModel | dict[str, object],
    *,
    max_age_s: int,
    stale_s: int | None = None,
) -> Response:
    if isinstance(body, BaseModel):
        content = body.model_dump_json().encode()
    else:
        content = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    etag = f'W/"{hashlib.sha256(content).hexdigest()[:32]}"'
    stale = stale_s if stale_s is not None else max_age_s
    headers = {
        "ETag": etag,
        "Cache-Control": f"public, max-age={max_age_s}, stale-while-revalidate={stale}",
        "Vary": "Accept-Language",
    }
    sent = _tags(request.headers.get("if-none-match"))
    if "*" in sent or etag in sent:
        return Response(status_code=304, headers=headers)
    return Response(content, media_type=JSON, headers=headers)


def _tags(header: str | None) -> set[str]:
    if not header:
        return set()
    # Weak comparison (RFC 9110): W/"x" and "x" name the same representation.
    tags = {tag.strip() for tag in header.split(",")}
    return tags | {f"W/{tag}" for tag in tags if not tag.startswith("W/")}


def cached_html(request: Request, html: bytes, *, max_age_s: int) -> Response:
    """A public page: the same ETag and lifetimes as JSON answers. The language is in the URL,
    so no ``Vary`` on cookies: one cached copy serves everyone."""
    etag = f'W/"{hashlib.sha256(html).hexdigest()[:32]}"'
    headers = {
        "ETag": etag,
        "Cache-Control": f"public, max-age={max_age_s}, stale-while-revalidate={max_age_s}",
        "Vary": "HX-Request",
    }
    sent = _tags(request.headers.get("if-none-match"))
    if "*" in sent or etag in sent:
        return Response(status_code=304, headers=headers)
    return Response(html, media_type="text/html; charset=utf-8", headers=headers)
