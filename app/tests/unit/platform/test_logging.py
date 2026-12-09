import io
import json
import logging
from typing import Any

import pytest
import structlog
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider

from abtal.platform.logging import configure_logging
from abtal.platform.settings import LogFormat, Settings

pytestmark = pytest.mark.unit


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _json_lines(stream: io.StringIO) -> list[dict[str, Any]]:
    return [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.fixture
def json_stream() -> io.StringIO:
    stream = io.StringIO()
    configure_logging(Settings(log_format=LogFormat.JSON), stream=stream)
    return stream


def test_events_are_json_lines_with_level_logger_and_utc_timestamp(
    json_stream: io.StringIO,
) -> None:
    structlog.get_logger("abtal.test").info("batch.staged", rows=42)

    [line] = _json_lines(json_stream)
    assert line["event"] == "batch.staged"
    assert line["rows"] == 42
    assert line["level"] == "info"
    assert line["logger"] == "abtal.test"
    assert line["timestamp"].endswith("Z")
    assert "trace_id" not in line


def test_events_inside_a_span_carry_its_trace_and_span_ids(json_stream: io.StringIO) -> None:
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("work") as span:
        structlog.get_logger("abtal.test").info("inside.span")

    [line] = _json_lines(json_stream)
    context = span.get_span_context()
    assert line["trace_id"] == trace.format_trace_id(context.trace_id)
    assert line["span_id"] == trace.format_span_id(context.span_id)


def test_stdlib_loggers_are_rendered_the_same_way(json_stream: io.StringIO) -> None:
    logging.getLogger("uvicorn.error").warning("port %s is busy", 8000)

    [line] = _json_lines(json_stream)
    assert line == line | {"event": "port 8000 is busy", "level": "warning"}
    assert line["logger"] == "uvicorn.error"


def test_uvicorn_access_log_is_silenced(json_stream: io.StringIO) -> None:
    logging.getLogger("uvicorn.access").info('127.0.0.1 - "GET / HTTP/1.1" 200')

    assert json_stream.getvalue() == ""


def test_exceptions_are_structured_in_json(json_stream: io.StringIO) -> None:
    try:
        raise ValueError("bad row")
    except ValueError:
        structlog.get_logger("abtal.test").exception("import.failed")

    [line] = _json_lines(json_stream)
    assert line["exception"][0]["exc_type"] == "ValueError"
    assert line["exception"][0]["exc_value"] == "bad row"


def test_level_setting_filters_lower_levels() -> None:
    stream = io.StringIO()
    configure_logging(Settings(log_format=LogFormat.JSON, log_level="WARNING"), stream=stream)

    structlog.get_logger("abtal.test").info("hidden")
    structlog.get_logger("abtal.test").warning("shown")

    assert [line["event"] for line in _json_lines(stream)] == ["shown"]


def test_auto_format_is_readable_text_on_a_terminal() -> None:
    stream = _Terminal()
    configure_logging(Settings(log_format=LogFormat.AUTO), stream=stream)

    structlog.get_logger("abtal.test").info("batch.staged", rows=42)

    output = stream.getvalue()
    assert "batch.staged" in output
    assert "rows" in output
    with pytest.raises(json.JSONDecodeError):
        json.loads(output)


def test_auto_format_is_json_when_not_a_terminal() -> None:
    stream = io.StringIO()
    configure_logging(Settings(log_format=LogFormat.AUTO), stream=stream)

    structlog.get_logger("abtal.test").info("batch.staged")

    assert _json_lines(stream)[0]["event"] == "batch.staged"
