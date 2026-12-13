"""The search module's event consumer, run by ``abtal worker``: keeps the athletes index current.

It binds ``athlete.#`` (names, aliases, clubs changed; merges once they exist) and ``result.#``
(a published, corrected or retracted result changes an athlete's sports). Each event names its
athletes; each one's document is rebuilt from Postgres, so the order events arrive in doesn't
matter. If Meilisearch is down, the event is retried, then dead-lettered (ADR-005).
"""

import structlog

from abtal.modules.search import service as search
from abtal.platform.consumers import EventConsumer
from abtal.platform.events import EventEnvelope
from abtal.platform.unit_of_work import UnitOfWork

logger = structlog.get_logger(__name__)


class SearchConsumer(EventConsumer):
    name = "search"
    bindings = ("athlete.#", "result.#")

    def __init__(self, meili: search.MeiliClient) -> None:
        self.meili = meili

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        for athlete_id in search.athletes_to_index(event.payload):
            searchable = await search.index_athlete(uow, self.meili, athlete_id)
            logger.info(
                "search.indexed",
                athlete_id=str(athlete_id),
                searchable=searchable,
                event_type=event.event_type,
            )
