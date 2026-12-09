"""The three run modes: api, worker and adapter (ADR-001, infra plan)."""

import io
import json
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from abtal import adapter_runner, main
from abtal.app import create_app
from abtal.platform.logging import configure_logging
from abtal.platform.settings import LogFormat, Settings
from abtal.workers import create_worker_app

pytestmark = pytest.mark.unit


@pytest.fixture
def uvicorn_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[tuple[Any, ...], dict[str, Any]]]:
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    return calls


def test_api_serves_the_api_factory_with_our_logging(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    assert main.main(["api"]) == 0

    [(args, kwargs)] = uvicorn_calls
    assert args == ("abtal.main:api_app",)
    assert kwargs == kwargs | {
        "factory": True,
        "host": "127.0.0.1",
        "port": 8000,
        "reload": False,
        "reload_dirs": None,
        "log_config": None,
        "access_log": False,
    }


def test_api_options_override_settings(
    monkeypatch: pytest.MonkeyPatch,
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    monkeypatch.setenv("ABTAL_HTTP_PORT", "9000")

    main.main(["api", "--reload", "--host", "0.0.0.0", "--port", "8123"])

    [(_, kwargs)] = uvicorn_calls
    assert (kwargs["host"], kwargs["port"], kwargs["reload"]) == ("0.0.0.0", 8123, True)
    assert kwargs["reload_dirs"][0].endswith("abtal")


def test_worker_serves_the_worker_factory(
    monkeypatch: pytest.MonkeyPatch,
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    monkeypatch.setenv("ABTAL_HTTP_PORT", "8001")

    main.main(["worker"])

    [(args, kwargs)] = uvicorn_calls
    assert args == ("abtal.main:worker_app",)
    assert kwargs["port"] == 8001


def test_a_command_is_required() -> None:
    with pytest.raises(SystemExit) as exited:
        main.main([])

    assert exited.value.code == 2


@pytest.mark.parametrize("factory", [main.api_app, main.worker_app])
def test_uvicorn_factories_build_apps_with_health_probes(
    monkeypatch: pytest.MonkeyPatch, factory: Any
) -> None:
    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)

    with TestClient(factory()) as client:
        assert client.get("/health/live").json() == {"status": "ok"}


@pytest.mark.parametrize("create", [create_app, create_worker_app])
def test_apps_build_with_default_settings(create: Any) -> None:
    with TestClient(create()) as client:
        assert client.get("/health/ready").status_code == 200


def test_unknown_adapter_source_fails_with_exit_code_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    stream = io.StringIO()
    monkeypatch.setattr(main, "configure_logging", lambda s: configure_logging(s, stream=stream))
    monkeypatch.setenv("ABTAL_LOG_FORMAT", "json")

    assert main.main(["adapter", "squashinfo"]) == adapter_runner.EXIT_UNKNOWN_SOURCE

    [line] = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert line == line | {"event": "adapter.unknown_source", "source": "squashinfo"}
    assert "trace_id" in line


def test_adapter_run_succeeds_for_a_known_source(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_logging(Settings(log_format=LogFormat.JSON), stream=io.StringIO())
    monkeypatch.setattr(adapter_runner, "known_sources", lambda: ["squashinfo"])

    assert adapter_runner.run("squashinfo") == 0
