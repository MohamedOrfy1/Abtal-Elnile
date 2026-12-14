"""The run modes: api, worker, relay, adapter and migrate (ADR-001, infra plan)."""

import io
import json
from datetime import date
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from abtal import adapter_runner, main, migrations
from abtal.app import create_app
from abtal.modules.competitions.domain import CatalogCounts
from abtal.platform import db as db_module
from abtal.platform.db import Database
from abtal.platform.logging import configure_logging
from abtal.platform.settings import LogFormat, Settings
from abtal.sports.registry import PluginLoadError, PluginRegistry, build_registry
from abtal.workers import create_relay_app, create_worker_app
from tests.contract.plugins import example_plugins

pytestmark = pytest.mark.unit

UNREACHABLE_POSTGRES = "postgresql+asyncpg://abtal:abtal@127.0.0.1:1/abtal"
UNREACHABLE_RABBITMQ = "amqp://abtal:abtal@127.0.0.1:1/"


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


@pytest.mark.parametrize("factory", [main.api_app, main.worker_app, main.relay_app])
def test_uvicorn_factories_build_apps_with_health_probes(
    monkeypatch: pytest.MonkeyPatch, factory: Any
) -> None:
    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    monkeypatch.setattr(db_module, "instrument", lambda _database, _telemetry: None)

    client = TestClient(factory())  # lifespan not started: nothing connects anywhere

    assert client.get("/health/live").json() == {"status": "ok"}


def test_relay_serves_the_relay_factory(
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
) -> None:
    main.main(["relay"])

    [(args, _)] = uvicorn_calls
    assert args == ("abtal.main:relay_app",)


def test_api_is_not_ready_without_postgres() -> None:
    app = create_app(database=Database(UNREACHABLE_POSTGRES))

    with TestClient(app) as client:
        response = client.get("/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"]["postgres"]["status"] == "fail"


@pytest.mark.parametrize("create", [create_worker_app, create_relay_app])
def test_worker_and_relay_are_not_ready_without_postgres_and_rabbitmq(
    monkeypatch: pytest.MonkeyPatch, create: Any
) -> None:
    monkeypatch.setenv("ABTAL_DATABASE_URL", UNREACHABLE_POSTGRES)
    monkeypatch.setenv("ABTAL_RABBITMQ_URL", UNREACHABLE_RABBITMQ)

    response = TestClient(create()).get("/health/ready")  # lifespan would fail to connect

    assert response.status_code == 503
    checks = response.json()["checks"]
    assert (checks["postgres"]["status"], checks["rabbitmq"]["status"]) == ("fail", "fail")


def test_migrate_upgrades_the_configured_database(monkeypatch: pytest.MonkeyPatch) -> None:
    upgraded: list[str] = []
    synced: list[PluginRegistry] = []

    async def sync(_settings: Settings, plugins: PluginRegistry) -> CatalogCounts:
        synced.append(plugins)
        return CatalogCounts(sports=2, disciplines=44, categories=17)

    monkeypatch.setattr(migrations, "upgrade", upgraded.append)
    monkeypatch.setattr(main, "_sync_catalog", sync)
    monkeypatch.setenv("ABTAL_DATABASE_URL", "postgresql+asyncpg://abtal:secret@db:5432/abtal")

    assert main.main(["migrate"]) == 0
    assert upgraded == ["postgresql+asyncpg://abtal:secret@db:5432/abtal"]
    assert set(synced[0].sports) == {
        "fencing",
        "pentathlon",
        "squash",
        "swimming",
    }  # the installed plug-ins


def test_a_failed_migration_exits_1_and_logs_why(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(_url: str) -> None:
        raise RuntimeError("relation already exists")

    monkeypatch.setattr(migrations, "upgrade", fail)
    stream = io.StringIO()
    monkeypatch.setattr(main, "configure_logging", lambda s: configure_logging(s, stream=stream))
    monkeypatch.setenv("ABTAL_LOG_FORMAT", "json")

    assert main.main(["migrate"]) == 1

    events = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert [event["event"] for event in events] == [
        "migrate.started",
        "plugins.loaded",
        "migrate.failed",
    ]
    assert events[-1]["exception"][0]["exc_value"] == "relation already exists"


def _json_logs(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    stream = io.StringIO()
    monkeypatch.setattr(main, "configure_logging", lambda s: configure_logging(s, stream=stream))
    monkeypatch.setenv("ABTAL_LOG_FORMAT", "json")
    return stream


def _events(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


def test_unknown_adapter_source_fails_with_exit_code_2(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    stream = _json_logs(monkeypatch)

    assert main.main(["adapter", "squashinfo"]) == adapter_runner.EXIT_UNKNOWN_SOURCE

    [line] = [event for event in _events(stream) if event["event"] == "adapter.unknown_source"]
    assert line == line | {"source": "squashinfo", "known_sources": ["uipm", "wikipedia_squash"]}
    assert "trace_id" in line


def test_an_adapter_refuses_to_run_without_a_contact(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    monkeypatch.delenv("ABTAL_ADAPTER_CONTACT", raising=False)
    stream = _json_logs(monkeypatch)

    assert main.main(["adapter", "wikipedia_squash"]) == adapter_runner.EXIT_NOT_CONFIGURED

    [line] = [event for event in _events(stream) if event["event"] == "adapter.no_contact"]
    assert "ABTAL_ADAPTER_CONTACT" in line["hint"]


def test_an_adapter_window_must_not_end_before_it_starts() -> None:
    stream = io.StringIO()
    configure_logging(Settings(log_format=LogFormat.JSON), stream=stream)
    plugins = build_registry(sports=[example_plugins.sport], sources=[example_plugins.source])
    settings = Settings(adapter_contact="https://example.org/contact")

    exit_code = adapter_runner.run(
        "example_results", plugins, settings, since=date(2026, 2, 1), until=date(2026, 1, 1)
    )

    assert exit_code == adapter_runner.EXIT_NOT_CONFIGURED
    assert '"adapter.bad_window"' in stream.getvalue()


def test_adapter_dates_are_read_from_the_command_line(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[dict[str, Any]] = []

    def run(*_args: Any, **kwargs: Any) -> int:
        calls.append(kwargs)
        return adapter_runner.EXIT_OK

    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    monkeypatch.setattr(adapter_runner, "run", run)

    exit_code = main.main(
        ["adapter", "wikipedia_squash", "--since", "2025-08-01", "--until", "2026-07-31"]
    )

    assert exit_code == adapter_runner.EXIT_OK
    assert (calls[0]["since"], calls[0]["until"]) == (date(2025, 8, 1), date(2026, 7, 31))


@pytest.mark.parametrize("factory", [main.api_app, main.worker_app, main.relay_app])
def test_a_broken_plugin_stops_start_up_with_every_problem_logged(
    monkeypatch: pytest.MonkeyPatch, factory: Any
) -> None:
    def broken() -> None:
        raise PluginLoadError(
            ["sport 'squash': key 'Squash' must match", "source 'psa': missing parse"]
        )

    monkeypatch.setattr(main, "install_globally", lambda _telemetry: None)
    monkeypatch.setattr(main, "load_registry", broken)
    stream = _json_logs(monkeypatch)

    with pytest.raises(SystemExit) as exited:
        factory()

    assert exited.value.code == 1
    [line] = [event for event in _events(stream) if event["event"] == "plugins.invalid"]
    assert line["problems"] == [
        "sport 'squash': key 'Squash' must match",
        "source 'psa': missing parse",
    ]


def test_a_broken_plugin_stops_migrate_before_the_schema_changes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> None:
        raise PluginLoadError(["sport 'squash': missing validate"])

    upgraded: list[str] = []
    monkeypatch.setattr(main, "load_registry", broken)
    monkeypatch.setattr(migrations, "upgrade", upgraded.append)
    _json_logs(monkeypatch)

    with pytest.raises(SystemExit) as exited:
        main.main(["migrate"])

    assert exited.value.code == 1
    assert upgraded == []


def test_apps_keep_the_plugin_registry_for_the_modules() -> None:
    plugins = build_registry(sports=[example_plugins.sport])

    app = create_app(database=Database(UNREACHABLE_POSTGRES), plugins=plugins)
    with TestClient(app):
        assert app.state.plugins.sport("example").key == "example"


@pytest.mark.parametrize("command", [["api"], ["worker"], ["relay"], ["migrate"], ["adapter", "x"]])
def test_production_refuses_to_start_on_local_default_secrets(
    monkeypatch: pytest.MonkeyPatch,
    uvicorn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]],
    command: list[str],
) -> None:
    monkeypatch.setenv("ABTAL_ENVIRONMENT", "production")
    monkeypatch.setenv("ABTAL_DATABASE_URL", "postgresql+asyncpg://app:s3cret@db:5432/abtal")
    monkeypatch.delenv("ABTAL_RABBITMQ_URL", raising=False)
    stream = _json_logs(monkeypatch)

    assert main.main(command) == main.EXIT_UNSAFE_SETTINGS

    assert uvicorn_calls == []
    [line] = [e for e in _events(stream) if e["event"] == "settings.local_defaults_in_production"]
    assert line["settings"] == ["rabbitmq_url", "redis_url", "oidc_client_secret", "meili_api_key"]
    assert "s3cret" not in stream.getvalue()


def test_reindex_fails_cleanly_when_search_is_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ABTAL_MEILI_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("ABTAL_DATABASE_URL", UNREACHABLE_POSTGRES)
    stream = _json_logs(monkeypatch)

    assert main.main(["reindex"]) == 1

    [line] = [e for e in _events(stream) if e["event"] == "reindex.failed"]
    assert "unreachable" in line["error"]
