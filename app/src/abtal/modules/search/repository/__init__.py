"""Meilisearch, over its HTTP API (ADR-006). The only code that talks to it.

Meilisearch applies writes as background tasks; ``wait`` follows one until it finishes, so a
consumer only acknowledges an event once its document is really indexed (or retries if it
failed). Reads are plain searches.
"""

import asyncio
import time
from collections.abc import Sequence
from typing import Any, Self

import httpx2

TIMEOUT_S = 10
TASK_TIMEOUT_S = 30
TASK_POLL_S = 0.05


class SearchUnavailableError(Exception):
    """Meilisearch can't be reached, or refused a request."""


class MissingError(SearchUnavailableError):
    """Meilisearch has no such index or document (404)."""


class MeiliClient:
    def __init__(self, http: httpx2.AsyncClient) -> None:
        self._http = http

    @classmethod
    def connect(cls, url: str, api_key: str) -> Self:
        return cls(
            httpx2.AsyncClient(
                base_url=url.rstrip("/"),
                headers={"Authorization": f"Bearer {api_key}"},
                timeout=TIMEOUT_S,
            )
        )

    async def close(self) -> None:
        await self._http.aclose()

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:  # noqa: ANN401  (JSON)
        try:
            response = await self._http.request(method, path, **kwargs)
        except httpx2.HTTPError as exc:
            raise SearchUnavailableError(f"Meilisearch unreachable: {type(exc).__name__}") from exc
        if response.status_code == httpx2.codes.NOT_FOUND:
            raise MissingError(f"Meilisearch has no {path}")
        if response.status_code >= httpx2.codes.BAD_REQUEST:
            code = _code(response)
            raise SearchUnavailableError(f"Meilisearch refused {method} {path}: {code}")
        return response.json() if response.content else None

    async def wait(self, task: dict[str, Any]) -> None:
        """Until the task has succeeded; raise if it failed or took too long."""
        deadline = time.monotonic() + TASK_TIMEOUT_S
        uid = task["taskUid"]
        while True:
            found = await self._call("GET", f"/tasks/{uid}")
            if found["status"] == "succeeded":
                return
            if found["status"] in {"failed", "canceled"}:
                error = (found.get("error") or {}).get("code", found["status"])
                raise SearchUnavailableError(f"Meilisearch task {uid} {found['status']}: {error}")
            if time.monotonic() > deadline:
                raise SearchUnavailableError(f"Meilisearch task {uid} still {found['status']}")
            await asyncio.sleep(TASK_POLL_S)

    async def ensure_index(self, index: str, settings: dict[str, object]) -> None:
        """Create the index if missing (primary key ``id``) and apply its settings."""
        try:
            await self._call("GET", f"/indexes/{index}")
        except MissingError:
            await self.wait(
                await self._call("POST", "/indexes", json={"uid": index, "primaryKey": "id"})
            )
        await self.wait(await self._call("PATCH", f"/indexes/{index}/settings", json=settings))

    async def upsert(self, index: str, documents: Sequence[dict[str, object]]) -> None:
        if documents:
            await self.wait(
                await self._call("PUT", f"/indexes/{index}/documents", json=list(documents))
            )

    async def delete(self, index: str, document_id: str) -> None:
        await self.wait(await self._call("DELETE", f"/indexes/{index}/documents/{document_id}"))

    async def delete_all(self, index: str) -> None:
        await self.wait(await self._call("DELETE", f"/indexes/{index}/documents"))

    async def search(
        self, index: str, query: str, *, filters: Sequence[str], limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        """The hits, best first, and Meilisearch's estimate of how many there are in all."""
        found = await self._call(
            "POST",
            f"/indexes/{index}/search",
            json={"q": query, "filter": list(filters), "limit": limit, "offset": offset},
        )
        return found["hits"], int(found.get("estimatedTotalHits", len(found["hits"])))

    async def ping(self) -> None:
        await self._call("GET", "/health")


def _code(response: httpx2.Response) -> str:
    try:
        return str(response.json().get("code", response.status_code))
    except ValueError:
        return str(response.status_code)
