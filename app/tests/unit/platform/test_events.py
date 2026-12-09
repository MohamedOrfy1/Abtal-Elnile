from datetime import UTC, datetime

import pytest
from opentelemetry.sdk.trace import TracerProvider
from pydantic import ValidationError

from abtal.platform.events import Actor, EventEnvelope, new_event
from abtal.platform.ids import new_id

pytestmark = pytest.mark.unit


def test_new_ids_are_uuid_v7_and_sort_in_creation_order() -> None:
    ids = [new_id() for _ in range(1000)]

    assert {i.version for i in ids} == {7}
    assert sorted(ids) == ids


def test_new_event_is_stamped_with_id_time_and_actor() -> None:
    actor = Actor(type="user", id="kc-1", role="editor")
    before = datetime.now(UTC)

    event = new_event("result.published.v1", {"result_id": "r1"}, actor)

    assert event.event_id.version == 7
    assert before <= event.occurred_at <= datetime.now(UTC)
    assert event.actor == actor
    assert event.payload == {"result_id": "r1"}
    assert event.aggregate_type == "result"


def test_new_event_carries_the_current_trace_context() -> None:
    tracer = TracerProvider().get_tracer("test")

    with tracer.start_as_current_span("request") as span:
        event = new_event("athlete.merged.v1", {}, Actor.system("test"))

    trace_id = f"{span.get_span_context().trace_id:032x}"
    assert event.trace_context["traceparent"].split("-")[1] == trace_id


def test_outside_a_span_the_trace_context_is_empty() -> None:
    assert new_event("athlete.merged.v1", {}, Actor.system("test")).trace_context == {}


@pytest.mark.parametrize(
    "event_type",
    ["result.published.v1", "ingestion.batch_completed.v1", "athlete.merged.v12"],
)
def test_event_types_follow_aggregate_verb_version(event_type: str) -> None:
    assert new_event(event_type, {}, Actor.system("test")).event_type == event_type


@pytest.mark.parametrize(
    "event_type",
    ["ResultPublished", "result.published", "result.published.v0", "result.published.1", ""],
)
def test_other_event_type_names_are_rejected(event_type: str) -> None:
    with pytest.raises(ValidationError):
        new_event(event_type, {}, Actor.system("test"))


def test_envelopes_round_trip_through_json() -> None:
    event = new_event("result.published.v1", {"result_id": str(new_id())}, Actor.system("relay"))

    assert EventEnvelope.model_validate_json(event.model_dump_json()) == event


def test_occurred_at_must_carry_a_timezone() -> None:
    event = new_event("result.published.v1", {}, Actor.system("test"))

    with pytest.raises(ValidationError):
        EventEnvelope.model_validate(event.model_dump() | {"occurred_at": datetime(2026, 1, 1)})  # noqa: DTZ001
