"""Every event contract is a valid schema, named by its event type, and every event the code
emits has one."""

import re

import pytest
from jsonschema import Draft202012Validator

from abtal.modules.athletes.service import ATHLETE_UPDATED
from abtal.modules.competitions.service import (
    COMPETITION_UPDATED,
    RESULT_CORRECTED,
    RESULT_PUBLISHED,
    RESULT_RETRACTED,
)
from abtal.modules.curation.service import BATCH_COMPLETED, BATCH_UPLOADED
from abtal.platform.events import EVENT_TYPE_PATTERN, Actor, new_event
from tests.contract.events.contracts import assert_matches_contract, contract, contract_names

pytestmark = pytest.mark.contract

EMITTED = [
    ATHLETE_UPDATED,
    COMPETITION_UPDATED,
    RESULT_PUBLISHED,
    RESULT_CORRECTED,
    RESULT_RETRACTED,
    BATCH_UPLOADED,
    BATCH_COMPLETED,
]


@pytest.mark.parametrize("event_type", contract_names())
def test_each_contract_is_a_valid_schema_named_by_its_event_type(event_type: str) -> None:
    schema = contract(event_type)

    Draft202012Validator.check_schema(schema)
    assert schema["properties"]["event_type"] == {"const": event_type}
    assert re.fullmatch(EVENT_TYPE_PATTERN, event_type)


@pytest.mark.parametrize("event_type", EMITTED)
def test_every_emitted_event_type_has_a_contract(event_type: str) -> None:
    assert event_type in contract_names()


def test_a_wrong_payload_breaks_the_contract() -> None:
    event = new_event(
        ATHLETE_UPDATED, {"athlete_id": "not-a-uuid", "changed_fields": []}, Actor.system("test")
    )

    with pytest.raises(AssertionError, match="breaks its contract"):
        assert_matches_contract(event)


def test_extra_payload_fields_are_allowed() -> None:
    payload = {"competition_id": "0193f1c3-0811-7e20-9a8b-7c6d5e4f3a2b", "added_later": True}

    assert_matches_contract(new_event(COMPETITION_UPDATED, payload, Actor.system("test")))
