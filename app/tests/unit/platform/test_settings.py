import pytest
from pydantic import ValidationError

from abtal.platform.settings import Environment, LogFormat, Settings

pytestmark = pytest.mark.unit


def test_defaults_suit_local_development() -> None:
    settings = Settings()

    assert settings.environment is Environment.LOCAL
    assert settings.log_level == "INFO"
    assert settings.log_format is LogFormat.AUTO
    assert (settings.http_host, settings.http_port) == ("127.0.0.1", 8000)
    assert settings.otlp_endpoint is None


def test_reads_prefixed_variables_and_the_standard_otlp_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ABTAL_ENVIRONMENT", "ci")
    monkeypatch.setenv("ABTAL_LOG_LEVEL", "debug")
    monkeypatch.setenv("ABTAL_LOG_FORMAT", "json")
    monkeypatch.setenv("ABTAL_HTTP_HOST", "0.0.0.0")
    monkeypatch.setenv("ABTAL_HTTP_PORT", "9000")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel-collector:4318")

    settings = Settings()

    assert settings.environment is Environment.CI
    assert settings.log_level == "DEBUG"
    assert settings.log_format is LogFormat.JSON
    assert (settings.http_host, settings.http_port) == ("0.0.0.0", 9000)
    assert settings.otlp_endpoint == "http://otel-collector:4318"


def test_fields_can_also_be_set_by_name() -> None:
    settings = Settings(otlp_endpoint="http://localhost:4318", log_level="warning")

    assert settings.otlp_endpoint == "http://localhost:4318"
    assert settings.log_level == "WARNING"


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        ("ABTAL_ENVIRONMENT", "staging"),
        ("ABTAL_LOG_LEVEL", "verbose"),
        ("ABTAL_HTTP_PORT", "70000"),
    ],
)
def test_rejects_invalid_values(monkeypatch: pytest.MonkeyPatch, variable: str, value: str) -> None:
    monkeypatch.setenv(variable, value)

    with pytest.raises(ValidationError):
        Settings()


def test_settings_are_immutable() -> None:
    settings = Settings()

    with pytest.raises(ValidationError):
        settings.http_port = 9000  # type: ignore[misc]


def test_connection_urls_default_to_the_local_stack_and_hide_passwords() -> None:
    settings = Settings()

    assert settings.database_url.get_secret_value() == (
        "postgresql+asyncpg://abtal:abtal@localhost:5432/abtal"
    )
    assert settings.rabbitmq_url.get_secret_value() == "amqp://abtal:abtal@localhost:5672/abtal"
    assert "abtal:abtal" not in repr(settings)
    assert "abtal:abtal" not in settings.model_dump_json()


def test_local_default_secrets_are_fine_outside_production() -> None:
    assert Settings().unsafe_for_production() == []
    assert Settings(environment=Environment.CI).unsafe_for_production() == []


def test_production_names_every_secret_left_at_its_local_default() -> None:
    settings = Settings(environment=Environment.PRODUCTION)

    assert settings.unsafe_for_production() == [
        "database_url",
        "rabbitmq_url",
        "redis_url",
        "oidc_client_secret",
        "meili_api_key",
    ]


def test_production_with_its_own_secrets_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ABTAL_ENVIRONMENT", "production")
    monkeypatch.setenv("ABTAL_DATABASE_URL", "postgresql+asyncpg://app:s3cret@db:5432/abtal")
    monkeypatch.setenv("ABTAL_RABBITMQ_URL", "amqp://app:s3cret@mq:5672/abtal")
    monkeypatch.setenv("ABTAL_REDIS_URL", "redis://:s3cret@redis:6379/0")
    monkeypatch.setenv("ABTAL_OIDC_CLIENT_SECRET", "s3cret")
    monkeypatch.setenv("ABTAL_MEILI_API_KEY", "s3cret")

    assert Settings().unsafe_for_production() == []


def test_one_missing_secret_is_named_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ABTAL_ENVIRONMENT", "production")
    monkeypatch.setenv("ABTAL_DATABASE_URL", "postgresql+asyncpg://app:s3cret@db:5432/abtal")

    assert Settings().unsafe_for_production() == [
        "rabbitmq_url",
        "redis_url",
        "oidc_client_secret",
        "meili_api_key",
    ]
