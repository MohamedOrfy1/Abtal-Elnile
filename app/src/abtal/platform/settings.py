"""Application settings, read from environment variables (ConfigMaps in production).

Our own settings use the ``ABTAL_`` prefix. The OTLP endpoint keeps its standard OpenTelemetry
name, so the Collector's usual configuration works unchanged.
"""

from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, SecretStr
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


# Secrets whose defaults are the local stack's throwaway credentials (compose.yaml). Fine on a
# laptop; in production each must come from its Sealed Secret, so a default there means the
# Secret is missing or misnamed.
LOCAL_ONLY_SECRETS = (
    "database_url",
    "rabbitmq_url",
    "redis_url",
    "oidc_client_secret",
    "meili_api_key",
)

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

    # Defaults match the local stack in compose.yaml; production sets them from Sealed Secrets.
    database_url: SecretStr = SecretStr("postgresql+asyncpg://abtal:abtal@localhost:5432/abtal")
    database_pool_size: int = Field(default=5, ge=1)
    rabbitmq_url: SecretStr = SecretStr("amqp://abtal:abtal@localhost:5672/abtal")

    # Outbox relay (ADR-005).
    relay_batch_size: int = Field(default=100, ge=1)
    relay_poll_interval_s: float = Field(default=0.5, gt=0)

    # Event consumers: attempts before a message goes to its dead-letter queue, and the delay
    # between attempts.
    consumer_max_attempts: int = Field(default=5, ge=1)
    consumer_retry_delay_s: float = Field(default=10.0, gt=0)

    # Curator sign-in (ADR-010): tokens must come from this issuer, for this audience. The keys
    # default to Keycloak's JWKS endpoint under the issuer; production fetches them in-cluster.
    oidc_issuer: str = "http://localhost:8080/realms/abtal"
    oidc_audience: str = "abtal-api"
    oidc_jwks_url: str | None = None

    # The curator console's browser sign-in (build step 12): the confidential client ``abtal-web``
    # (authorization code flow with PKCE). Keycloak sends the browser back to
    # ``<public_url>/console/auth/callback``, so public_url is where people reach the app.
    public_url: str = "http://localhost:8000"
    oidc_client_id: str = "abtal-web"
    oidc_client_secret: SecretStr = SecretStr("abtal-web-local-secret")

    # Console sessions live in Redis (a cache: losing it only signs curators out). The browser
    # holds a random session ID; the tokens never leave the server.
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    session_ttl_s: int = Field(default=8 * 3600, ge=60)  # a working day, renewed on each visit

    # Athlete search (ADR-006). The API searches with this key and the worker indexes with it;
    # production gives each a scoped key from its Sealed Secret.
    meili_url: str = "http://localhost:7700"
    meili_api_key: SecretStr = SecretStr("abtal-local-master-key")

    # Largest CSV a curator may upload (10,000 rows fit in about 2 MB).
    csv_max_bytes: int = Field(default=5_000_000, ge=1)

    # Where raw pages from source adapters are kept as provenance (ADR-007). A folder for now;
    # production moves them to Cloudflare R2 (build step 16).
    document_store_dir: Path = Path("var/documents")

    # Source adapters (ADR-007). The contact goes in the User-Agent, so a site can reach whoever
    # runs the adapter (Wikimedia's policy asks for it): an email address or a web page. No
    # default: `abtal adapter` refuses to run without one.
    adapter_contact: str | None = None
    adapter_window_days: int = Field(default=365, ge=1)  # how far back a run looks by default
    adapter_timeout_s: float = Field(default=30.0, gt=0)
    adapter_max_attempts: int = Field(default=4, ge=1)
    adapter_max_page_bytes: int = Field(default=20_000_000, ge=1)

    def unsafe_for_production(self) -> list[str]:
        """The names (never the values) of secrets still at their local defaults, in production."""
        if self.environment is not Environment.PRODUCTION:
            return []
        fields = type(self).model_fields
        return [name for name in LOCAL_ONLY_SECRETS if getattr(self, name) == fields[name].default]

    @property
    def jwks_url(self) -> str:
        return self.oidc_jwks_url or f"{self.oidc_issuer}/protocol/openid-connect/certs"
