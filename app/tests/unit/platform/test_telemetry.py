import pytest
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from abtal import __version__
from abtal.platform.settings import Environment, Settings
from abtal.platform.telemetry import create_telemetry, current_trace_id

pytestmark = pytest.mark.unit


def _span_exporters(provider: TracerProvider) -> list[object]:
    processors = provider._active_span_processor._span_processors
    return [p.span_exporter for p in processors if isinstance(p, BatchSpanProcessor)]


def test_resource_names_the_service_version_and_environment() -> None:
    settings = Settings(environment=Environment.PRODUCTION)

    telemetry = create_telemetry(settings, "abtal-api")

    attributes = telemetry.tracer_provider.resource.attributes
    assert attributes["service.name"] == "abtal-api"
    assert attributes["service.version"] == __version__
    assert attributes["deployment.environment.name"] == "production"


def test_nothing_is_exported_without_an_otlp_endpoint() -> None:
    telemetry = create_telemetry(Settings(), "abtal-api")

    assert _span_exporters(telemetry.tracer_provider) == []


def test_spans_are_exported_to_the_collector_when_an_endpoint_is_set() -> None:
    telemetry = create_telemetry(Settings(otlp_endpoint="http://collector:4318/"), "abtal-api")

    [exporter] = _span_exporters(telemetry.tracer_provider)
    assert isinstance(exporter, OTLPSpanExporter)
    assert exporter._endpoint == "http://collector:4318/v1/traces"
    telemetry.shutdown()


def test_current_trace_id_is_none_outside_a_span() -> None:
    assert current_trace_id() is None


def test_current_trace_id_is_32_hex_characters_inside_a_span() -> None:
    tracer = create_telemetry(Settings(), "abtal-api").tracer_provider.get_tracer("test")

    with tracer.start_as_current_span("work") as span:
        trace_id = current_trace_id()

    assert trace_id == f"{span.get_span_context().trace_id:032x}"
