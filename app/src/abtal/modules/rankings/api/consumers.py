"""The rankings module's event consumers, run by ``abtal worker``.

Rankings and records listen on separate queues, so a problem rebuilding one never holds up the
other. Both bind ``result.#``: published today, corrected and retracted when those arrive. Each
reads current state from Postgres, so the order events arrive in doesn't matter (API contracts:
"Rules for consumers").
"""

from datetime import UTC, datetime

import structlog

from abtal.modules.rankings import service as rankings
from abtal.platform.consumers import EventConsumer
from abtal.platform.events import EventEnvelope
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.registry import PluginRegistry

logger = structlog.get_logger(__name__)


def _lag_s(event: EventEnvelope) -> float:
    """Seconds from the event to its read model being rebuilt (FR-10 asks for under 60)."""
    return round((datetime.now(UTC) - event.occurred_at).total_seconds(), 3)


class RankingsConsumer(EventConsumer):
    name = "rankings"
    bindings = ("result.#",)

    def __init__(self, plugins: PluginRegistry) -> None:
        self.plugins = plugins

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        keys = rankings.ranking_keys_of(event.payload)
        for key in keys:
            entries = await rankings.rebuild_ranking(uow, self.plugins, key)
            logger.info(
                "rankings.rebuilt",
                sport=key.sport,
                discipline=key.discipline,
                category=key.category,
                season=key.season,
                entries=len(entries),
                lag_s=_lag_s(event),
            )


class RecordsConsumer(EventConsumer):
    name = "records"
    bindings = ("result.#",)

    def __init__(self, plugins: PluginRegistry) -> None:
        self.plugins = plugins

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        for key in rankings.record_keys_of(rankings.ranking_keys_of(event.payload)):
            history = await rankings.rebuild_records(uow, self.plugins, key)
            logger.info(
                "records.rebuilt",
                sport=key.sport,
                discipline=key.discipline,
                category=key.category,
                records=len(history),
                lag_s=_lag_s(event),
            )
