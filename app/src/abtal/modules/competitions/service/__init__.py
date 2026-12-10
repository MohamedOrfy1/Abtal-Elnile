"""The competitions module's public interface: the sport catalog, competitions and their events.

Every change other modules care about records ``competition.updated.v1`` in the same unit of work.
"""

from uuid import UUID

from abtal.modules.competitions import repository as repo
from abtal.modules.competitions.domain import (
    CatalogCounts,
    Competition,
    CompetitionNotFoundError,
    Event,
    NewCompetition,
    NewEvent,
    UnknownInCatalogError,
    check_event_date,
    check_new_competition,
)
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.registry import PluginRegistry

COMPETITION_UPDATED = "competition.updated.v1"

# Display names for the catalog's sport rows; a sport without one shows its key.
SPORT_NAMES = {
    "squash": ("إسكواش", "Squash"),
    "swimming": ("سباحة", "Swimming"),
    "weightlifting": ("رفع أثقال", "Weightlifting"),
    "pentathlon": ("خماسي حديث", "Modern pentathlon"),
}


async def sync_catalog(uow: UnitOfWork, plugins: PluginRegistry) -> CatalogCounts:
    """Mirror every installed sport plug-in into the catalog tables. Never deletes: old results
    may still use a discipline a plug-in has since dropped."""
    disciplines = categories = 0
    for key, plugin in sorted(plugins.sports.items()):
        name_ar, name_en = SPORT_NAMES.get(key, (key, key.replace("_", " ").title()))
        await repo.upsert_sport(
            uow.session, key, name_ar, name_en, plugins.versions.get(key, "unknown")
        )
        disciplines += await repo.upsert_disciplines(uow.session, key, plugin.disciplines)
        categories += await repo.upsert_categories(uow.session, key, plugin.categories)
    return CatalogCounts(len(plugins.sports), disciplines, categories)


async def create_competition(uow: UnitOfWork, new: NewCompetition, actor: Actor) -> Competition:
    check_new_competition(new)
    if not await repo.sport_exists(uow.session, new.sport_key):
        raise UnknownInCatalogError(f"no sport {new.sport_key!r} in the catalog")
    created = Competition(
        id=new_id(),
        sport_key=new.sport_key,
        name_ar=" ".join(new.name_ar.split()) if new.name_ar else None,
        name_en=" ".join(new.name_en.split()),
        level=new.level,
        start_date=new.start_date,
        end_date=new.end_date,
        city=new.city,
        country=new.country,
    )
    await repo.insert_competition(uow.session, created)
    await _announce(uow, created.id, actor)
    return created


async def add_event(uow: UnitOfWork, competition_id: UUID, new: NewEvent, actor: Actor) -> Event:
    """An event (a draw, a race) in the competition, for a discipline and category of its sport."""
    found = await get_competition(uow, competition_id)
    check_event_date(found, new.event_date)
    if not await repo.discipline_exists(uow.session, found.sport_key, new.discipline_key):
        raise UnknownInCatalogError(f"{found.sport_key} has no discipline {new.discipline_key!r}")
    category_id = await repo.category_id(uow.session, found.sport_key, new.category_key)
    if category_id is None:
        raise UnknownInCatalogError(f"{found.sport_key} has no category {new.category_key!r}")
    created = Event(
        new_id(),
        competition_id,
        found.sport_key,
        new.discipline_key,
        category_id,
        new.round,
        new.event_date,
    )
    await repo.insert_event(uow.session, created)
    await _announce(uow, competition_id, actor)
    return created


async def get_competition(uow: UnitOfWork, competition_id: UUID) -> Competition:
    found = await repo.get_competition(uow.session, competition_id)
    if found is None:
        raise CompetitionNotFoundError(f"no competition {competition_id}")
    return found


async def events_of(uow: UnitOfWork, competition_id: UUID) -> list[Event]:
    return await repo.events_of(uow.session, competition_id)


async def _announce(uow: UnitOfWork, competition_id: UUID, actor: Actor) -> None:
    payload = {"competition_id": str(competition_id)}
    await uow.record_event(
        new_event(COMPETITION_UPDATED, payload, actor), aggregate_id=competition_id
    )
