"""OpenTelemetry setup (ADR-011).

Spans are always recorded, so every log line and response carries a real trace ID, locally too.
They are exported over OTLP/HTTP only when an endpoint is configured (the Collector in the
cluster). Other standard ``OTEL_*`` variables, such as headers or sampling, are read by the SDK.
"""

from dataclasses import dataclass

from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import MetricReader, PeriodicExportingMetricReader
from opentelemetry.sdk.resources import SERVICE_NAME, SERVICE_VERSION, Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

from abtal import __version__
from abtal.platform.settings import Settings


@dataclass(frozen=True)
class Telemetry:
    tracer_provider: TracerProvider
    meter_provider: MeterProvider

    def shutdown(self) -> None:
        """Flush and stop exporting; call once, when the process stops."""
        self.tracer_provider.shutdown()
        self.meter_provider.shutdown()


def create_telemetry(settings: Settings, service_name: str) -> Telemetry:
    resource = Resource.create(
        {
            SERVICE_NAME: service_name,
            SERVICE_VERSION: __version__,
            "deployment.environment.name": settings.environment.value,
        }
    )
    tracer_provider = TracerProvider(resource=resource)
    readers: list[MetricReader] = []
    if settings.otlp_endpoint:
        base = settings.otlp_endpoint.rstrip("/")
        tracer_provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=f"{base}/v1/traces"))
        )
        readers.append(
            PeriodicExportingMetricReader(OTLPMetricExporter(endpoint=f"{base}/v1/metrics"))
        )
    return Telemetry(tracer_provider, MeterProvider(resource=resource, metric_readers=readers))


def install_globally(telemetry: Telemetry) -> None:
    """Make these providers the process-wide default. Entry points only, once per process."""
    trace.set_tracer_provider(telemetry.tracer_provider)
    metrics.set_meter_provider(telemetry.meter_provider)


def current_trace_id() -> str | None:
    """The active span's trace ID as 32 hex characters, or None outside a span."""
    context = trace.get_current_span().get_span_context()
    return trace.format_trace_id(context.trace_id) if context.is_valid else None
