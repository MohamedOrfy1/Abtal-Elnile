"""Unit tests run with default settings and leave global logging as they found it."""

import logging
import os
from collections.abc import Iterator

import pytest
import structlog


@pytest.fixture(autouse=True)
def _isolated_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ignore ABTAL_* and OTEL_* variables from the developer's shell or .env."""
    for name in os.environ:
        if name.startswith(("ABTAL_", "OTEL_")):
            monkeypatch.delenv(name)


@pytest.fixture(autouse=True)
def _restore_logging() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    access = logging.getLogger("uvicorn.access")
    access_handlers, access_propagate = access.handlers[:], access.propagate
    yield
    root.handlers, root.level = handlers, level
    access.handlers, access.propagate = access_handlers, access_propagate
    structlog.reset_defaults()
