"""Domain events and their envelope (API contracts: "Event contract").

Events are facts named ``<aggregate>.<past_tense_verb>.v<N>``; a breaking change is a new name.
They carry IDs rather than whole objects, and the trace context of the request that raised them,
so one trace follows an event from the API through RabbitMQ to every consumer.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from opentelemetry import propagate
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

from abtal.platform.ids import new_id

EVENT_TYPE_PATTERN = r"^[a-z][a-z_]*\.[a-z][a-z_]*\.v[1-9][0-9]*$"

EventType = Annotated[str, StringConstraints(pattern=EVENT_TYPE_PATTERN)]


class Actor(BaseModel):
    """Who caused the event: a signed-in user (Keycloak subject and role) or a system process."""

    model_config = ConfigDict(frozen=True)

    type: Literal["user", "system"]
    id: str
    role: str | None = None

    @classmethod
    def system(cls, name: str) -> Self:
        return cls(type="system", id=name)


class EventEnvelope(BaseModel):
    model_config = ConfigDict(frozen=True)

    event_id: UUID
    event_type: EventType
    occurred_at: AwareDatetime
    actor: Actor
    trace_context: dict[str, str] = Field(default_factory=dict)
    payload: dict[str, Any]

    @property
    def aggregate_type(self) -> str:
        """``result`` for ``result.published.v1``."""
        return self.event_type.split(".", 1)[0]


def new_event(event_type: str, payload: Mapping[str, Any], actor: Actor) -> EventEnvelope:
    """A new event stamped with a UUIDv7, the current time and the current trace context."""
    trace_context: dict[str, str] = {}
    propagate.inject(trace_context)
    return EventEnvelope(
        event_id=new_id(),
        event_type=event_type,
        occurred_at=datetime.now(UTC),
        actor=actor,
        trace_context=trace_context,
        payload=dict(payload),
    )
