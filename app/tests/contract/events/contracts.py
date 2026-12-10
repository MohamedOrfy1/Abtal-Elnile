"""The event contracts in ``contracts/events/``: one JSON Schema per event type and version.

Producer tests pass every event they emit through ``assert_matches_contract`` (API contracts:
"Producer tests validate every emitted event").
"""

import json
from functools import cache
from pathlib import Path
from typing import Any

from abtal.platform.events import EventEnvelope
from abtal.sports.schemas import validate_against

EVENTS_DIR = Path(__file__).resolve().parents[4] / "contracts" / "events"


@cache
def contract(event_type: str) -> dict[str, Any]:
    path = EVENTS_DIR / f"{event_type}.json"
    assert path.exists(), f"no contract for {event_type}: add contracts/events/{event_type}.json"
    schema: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return schema


def assert_matches_contract(event: EventEnvelope) -> None:
    message = event.model_dump(mode="json")
    issues = validate_against(contract(event.event_type), message)
    assert not issues, f"{event.event_type} breaks its contract: {issues}"


def contract_names() -> list[str]:
    return sorted(path.stem for path in EVENTS_DIR.glob("*.json"))
