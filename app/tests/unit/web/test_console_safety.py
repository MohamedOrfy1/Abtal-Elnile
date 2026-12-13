"""The console only sends people back to its own pages."""

import pytest

from abtal.web.console import HOME, safe_next

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("asked", "sent_to"),
    [
        ("/console/staged/1?done=verified", "/console/staged/1?done=verified"),
        ("/console/queue", "/console/queue"),
        (None, HOME),
        ("", HOME),
        ("https://evil.example/console", HOME),
        ("//evil.example/console", HOME),
        ("/\\evil.example", HOME),
        ("/v1/athletes", HOME),
        ("javascript:alert(1)", HOME),
    ],
)
def test_next_is_a_console_path_or_the_queue(asked: str | None, sent_to: str) -> None:
    assert safe_next(asked) == sent_to
