"""Application settings, read from environment variables (ConfigMaps in production).

Our own settings use the ``ABTAL_`` prefix. The OTLP endpoint keeps its standard OpenTelemetry
name, so the Collector's usual configuration works unchanged.
"""

from enum import StrEnum
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Environment(StrEnum):
    LOCAL = "local"
    CI = "ci"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    AUTO = "auto"  # console on a terminal, JSON otherwise (containers)
    CONSOLE = "console"
    JSON = "json"


def _upper(value: object) -> object:
    return value.upper() if isinstance(value, str) else value


LogLevel = Annotated[Literal["DEBUG", "INFO", "WARNING", "ERROR"], BeforeValidator(_upper)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="ABTAL_",
        extra="ignore",
        frozen=True,
        validate_by_name=True,
        validate_by_alias=True,
    )

    environment: Environment = Environment.LOCAL
    log_level: LogLevel = "INFO"
    log_format: LogFormat = LogFormat.AUTO

    # Where `abtal api` and `abtal worker` listen. The image sets the host to 0.0.0.0.
    http_host: str = "127.0.0.1"
    http_port: int = Field(default=8000, ge=1, le=65535)

    # OTLP/HTTP base URL of the OpenTelemetry Collector, e.g. http://otel-collector:4318.
    # Unset: spans are still recorded (trace IDs in logs and responses) but not exported.
    otlp_endpoint: str | None = Field(default=None, alias="OTEL_EXPORTER_OTLP_ENDPOINT")
