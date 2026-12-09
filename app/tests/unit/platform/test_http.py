"""The shared HTTP base: problem details, X-Trace-Id, access log, health probes, tracing."""

import asyncio
import io
import json
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI, HTTPException, Query
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from abtal.platform.http import HealthChecks, create_http_app
from abtal.platform.http.problems import json_pointer
from abtal.platform.logging import configure_logging
from abtal.platform.settings import LogFormat, Settings
from abtal.platform.telemetry import create_telemetry

pytestmark = pytest.mark.unit


class Harness:
    def __init__(self, checks: HealthChecks) -> None:
        settings = Settings(log_format=LogFormat.JSON)
        self.logs = io.StringIO()
        configure_logging(settings, stream=self.logs)
        self.spans = InMemorySpanExporter()
        telemetry = create_telemetry(settings, "abtal-test")
        telemetry.tracer_provider.add_span_processor(SimpleSpanProcessor(self.spans))
        self.app = create_http_app(title="test", telemetry=telemetry, health_checks=checks)
        _add_test_routes(self.app)

    def log_lines(self) -> list[dict[str, Any]]:
        return [json.loads(line) for line in self.logs.getvalue().splitlines()]

    def server_spans(self) -> list[ReadableSpan]:
        return [span for span in self.spans.get_finished_spans() if span.parent is None]


def _add_test_routes(app: FastAPI) -> None:
    @app.get("/items/{item_id}")
    async def item(item_id: int, limit: int = Query(default=10, le=100)) -> dict[str, int]:
        return {"item_id": item_id, "limit": limit}

    @app.get("/teapot")
    async def teapot() -> None:
        raise HTTPException(status_code=418, detail="Only tea here.")

    @app.get("/unofficial")
    async def unofficial() -> None:
        raise HTTPException(status_code=599)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("database password is hunter2")


@pytest.fixture
def checks() -> HealthChecks:
    return HealthChecks(timeout_s=0.05)


@pytest.fixture
def harness(checks: HealthChecks) -> Harness:
    return Harness(checks)


@pytest.fixture
def client(harness: Harness) -> Iterator[TestClient]:
    with TestClient(harness.app, raise_server_exceptions=False) as test_client:
        yield test_client


# ---------------------------------------------------------------- problem details


def test_unknown_path_is_a_problem_with_the_trace_id(client: TestClient, harness: Harness) -> None:
    response = client.get("/nope")

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
    trace_id = response.headers["x-trace-id"]
    assert response.json() == {
        "type": "about:blank",
        "title": "Not Found",
        "status": 404,
        "instance": "/nope",
        "trace_id": trace_id,
    }
    [span] = harness.server_spans()
    assert f"{span.context.trace_id:032x}" == trace_id


def test_http_exception_detail_is_kept(client: TestClient) -> None:
    body = client.get("/teapot").json()

    assert body["status"] == 418
    assert body["title"] == "I'm a Teapot"
    assert body["detail"] == "Only tea here."


def test_wrong_method_is_a_problem_and_keeps_the_allow_header(client: TestClient) -> None:
    response = client.post("/items/1")

    assert response.status_code == 405
    assert response.headers["allow"] == "GET"
    assert response.json()["title"] == "Method Not Allowed"


def test_validation_errors_list_json_pointers(client: TestClient) -> None:
    response = client.get("/items/abc", params={"limit": 500})

    assert response.status_code == 422
    body = response.json()
    assert body["title"] == "Unprocessable Content"
    assert {error["pointer"] for error in body["errors"]} == {"#/path/item_id", "#/query/limit"}
    assert all(error["detail"] for error in body["errors"])


def test_unhandled_errors_are_500_problems_that_hide_internals(
    client: TestClient, harness: Harness
) -> None:
    response = client.get("/boom")

    assert response.status_code == 500
    trace_id = response.headers["x-trace-id"]
    body = response.json()
    assert body == {
        "type": "about:blank",
        "title": "Internal Server Error",
        "status": 500,
        "instance": "/boom",
        "trace_id": trace_id,
    }
    assert "hunter2" not in response.text
    [logged] = [line for line in harness.log_lines() if line["event"] == "http.unhandled_exception"]
    assert logged["trace_id"] == trace_id
    assert logged["exception"][0]["exc_type"] == "RuntimeError"


def test_unregistered_status_codes_get_a_generic_title(client: TestClient) -> None:
    body = client.get("/unofficial").json()

    assert (body["status"], body["title"]) == (599, "Error")


def test_untraced_requests_still_get_problems_just_without_a_trace_id(
    client: TestClient,
) -> None:
    response = client.post("/health/live")  # probe paths are not traced

    assert response.status_code == 405
    assert "trace_id" not in response.json()
    assert "x-trace-id" not in response.headers


@pytest.mark.parametrize(
    ("location", "pointer"),
    [
        (("query", "limit"), "#/query/limit"),
        (("body", "results", 0, "time_ms"), "#/body/results/0/time_ms"),
        (("body", "a/b~c"), "#/body/a~1b~0c"),
    ],
)
def test_json_pointer_escapes_per_rfc_6901(location: tuple[str | int, ...], pointer: str) -> None:
    assert json_pointer(location) == pointer


# ---------------------------------------------------------------- trace header and access log


def test_successful_responses_carry_x_trace_id(client: TestClient, harness: Harness) -> None:
    response = client.get("/items/7", params={"limit": 5})

    assert response.json() == {"item_id": 7, "limit": 5}
    [span] = harness.server_spans()
    assert response.headers["x-trace-id"] == f"{span.context.trace_id:032x}"


def test_each_request_is_logged_once_with_its_trace_id(
    client: TestClient, harness: Harness
) -> None:
    response = client.get("/items/7", params={"limit": 5})

    [access] = [line for line in harness.log_lines() if line["event"] == "http.request"]
    assert access == access | {"method": "GET", "path": "/items/7", "status": 200}
    assert access["trace_id"] == response.headers["x-trace-id"]
    assert isinstance(access["duration_ms"], float)


def test_failed_requests_are_logged_with_status_500(client: TestClient, harness: Harness) -> None:
    client.get("/boom")

    [access] = [line for line in harness.log_lines() if line["event"] == "http.request"]
    assert access["status"] == 500


# ---------------------------------------------------------------- health


def test_liveness_is_ok_and_never_cached(client: TestClient) -> None:
    response = client.get("/health/live")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
    assert response.headers["cache-control"] == "no-store"


def test_readiness_with_no_checks_is_ok(client: TestClient) -> None:
    response = client.get("/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {}}
    assert response.headers["cache-control"] == "no-store"


def test_readiness_reports_every_check_and_fails_if_one_fails(
    client: TestClient, checks: HealthChecks
) -> None:
    async def postgres() -> None:
        return None

    async def search() -> None:
        raise ConnectionError("connection refused")

    checks.add("postgres", postgres)
    checks.add("search", search)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {
            "postgres": {"status": "ok", "error": None},
            "search": {"status": "fail", "error": "ConnectionError: connection refused"},
        },
    }


def test_readiness_fails_a_check_that_hangs(client: TestClient, checks: HealthChecks) -> None:
    async def stuck() -> None:
        await asyncio.sleep(10)

    checks.add("postgres", stuck)

    response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["postgres"] == {
        "status": "fail",
        "error": "timed out after 0.05 s",
    }


def test_a_check_name_can_only_be_registered_once(checks: HealthChecks) -> None:
    async def check() -> None:
        return None

    checks.add("postgres", check)

    with pytest.raises(ValueError, match="already registered"):
        checks.add("postgres", check)


def test_probes_are_neither_traced_nor_logged(client: TestClient, harness: Harness) -> None:
    live = client.get("/health/live")
    client.get("/health/ready")

    assert "x-trace-id" not in live.headers
    assert harness.server_spans() == []
    assert [line for line in harness.log_lines() if line["event"] == "http.request"] == []


def test_lifespan_logs_start_and_stop(harness: Harness) -> None:
    with TestClient(harness.app):
        pass

    events = [line["event"] for line in harness.log_lines()]
    assert events == ["process.started", "process.stopping"]
