"""The curation module's event consumers, run by ``abtal worker``."""

from uuid import UUID

from abtal.modules.curation import service as curation
from abtal.platform.consumers import EventConsumer
from abtal.platform.events import EventEnvelope
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.registry import PluginRegistry


class CsvImportConsumer(EventConsumer):
    """Stages the rows of each uploaded CSV, so the upload itself answers at once (FR-15)."""

    name = "csv_import"
    bindings = (curation.BATCH_UPLOADED,)

    def __init__(self, plugins: PluginRegistry) -> None:
        self.plugins = plugins

    async def handle(self, event: EventEnvelope, uow: UnitOfWork) -> None:
        await curation.stage_batch(uow, self.plugins, UUID(event.payload["batch_id"]))
