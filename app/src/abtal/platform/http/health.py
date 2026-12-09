"""Liveness and readiness probes for Kubernetes: ``/health/live`` and ``/health/ready``.

Liveness only says the process is serving; it never checks dependencies, so an outage elsewhere
does not get healthy pods restarted. Readiness runs the checks that components register (Postgres
in build step 4). A failing or hanging check answers 503, which takes the pod out of the Service.
Dependencies that reads can live without, such as RabbitMQ, are deliberately not readiness checks.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel

ReadinessCheck = Callable[[], Awaitable[None]]
"""Returns when the dependency is usable; raises otherwise."""

LIVE_PATH = "/health/live"
READY_PATH = "/health/ready"
PATHS = (LIVE_PATH, READY_PATH)


class CheckResult(BaseModel):
    status: Literal["ok", "fail"]
    error: str | None = None


class LiveResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadyResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckResult]


class HealthChecks:
    """Named readiness checks, run concurrently, each with a time limit."""

    def __init__(self, timeout_s: float = 2.0) -> None:
        self._checks: dict[str, ReadinessCheck] = {}
        self._timeout_s = timeout_s

    def add(self, name: str, check: ReadinessCheck) -> None:
        if name in self._checks:
            raise ValueError(f"readiness check {name!r} is already registered")
        self._checks[name] = check

    async def run(self) -> dict[str, CheckResult]:
        names = list(self._checks)
        results = await asyncio.gather(*(self._run_one(self._checks[name]) for name in names))
        return dict(zip(names, results, strict=True))

    async def _run_one(self, check: ReadinessCheck) -> CheckResult:
        try:
            async with asyncio.timeout(self._timeout_s):
                await check()
        except TimeoutError:
            return CheckResult(status="fail", error=f"timed out after {self._timeout_s:g} s")
        except Exception as exc:  # a broken check must fail the probe, not crash it
            return CheckResult(status="fail", error=f"{type(exc).__name__}: {exc}")
        return CheckResult(status="ok")


def health_router(checks: HealthChecks) -> APIRouter:
    router = APIRouter(tags=["health"])
    no_store = {"Cache-Control": "no-store"}

    @router.get(LIVE_PATH, summary="Liveness probe")
    async def live(response: Response) -> LiveResponse:
        response.headers.update(no_store)
        return LiveResponse()

    @router.get(
        READY_PATH,
        summary="Readiness probe",
        responses={503: {"model": ReadyResponse, "description": "A readiness check failed"}},
    )
    async def ready(response: Response) -> ReadyResponse:
        results = await checks.run()
        is_ready = all(result.status == "ok" for result in results.values())
        response.headers.update(no_store)
        if not is_ready:
            response.status_code = 503
        return ReadyResponse(status="ok" if is_ready else "unavailable", checks=results)

    return router
