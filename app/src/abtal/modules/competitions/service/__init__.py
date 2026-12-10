"""The competitions module's public interface: the sport catalog, competitions, their events, and
published results.

Every change other modules care about records an event in the same unit of work:
``competition.updated.v1`` for competitions and events, ``result.published.v1`` for results.
Who may publish is the caller's business (the curation module lets only editors).
"""

from datetime import UTC, datetime
from uuid import UUID

from abtal.modules.competitions import repository as repo
from abtal.modules.competitions.domain import (
    CatalogCounts,
    Competition,
    CompetitionLevel,
    CompetitionNotFoundError,
    CompetitionsError,
    Event,
    EventNotFoundError,
    InvalidCompetitionError,
    InvalidResultError,
    NewCompetition,
    NewEvent,
    NewResult,
    Result,
    ResultStatus,
    Round,
    UnknownInCatalogError,
    check_event_date,
    check_new_competition,
    check_rank,
)
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.contracts import RankingInput
from abtal.sports.registry import PluginRegistry

# The module's public interface: these functions and the types they take, return and raise.
# Other modules import only from here (import-linter), never from domain or repository.
__all__ = [
    "COMPETITION_UPDATED",
    "RESULT_PUBLISHED",
    "CatalogCounts",
    "Competition",
    "CompetitionLevel",
    "CompetitionNotFoundError",
    "CompetitionsError",
    "Event",
    "EventNotFoundError",
    "InvalidCompetitionError",
    "InvalidResultError",
    "NewCompetition",
    "NewEvent",
    "NewResult",
    "Result",
    "ResultStatus",
    "Round",
    "UnknownInCatalogError",
    "add_event",
    "category_id_of",
    "create_competition",
    "events_of",
    "find_or_create_competition",
    "find_or_create_event",
    "get_competition",
    "get_result",
    "publish_result",
    "ranking_inputs",
    "sync_catalog",
]

COMPETITION_UPDATED = "competition.updated.v1"
RESULT_PUBLISHED = "result.published.v1"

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


async def find_or_create_competition(
    uow: UnitOfWork, new: NewCompetition, actor: Actor
) -> Competition:
    """The sport's competition with this English name (ignoring case and spacing), its dates
    widened to cover ``new``'s if needed; or a new competition. Imports name competitions, they
    don't know our IDs."""
    check_new_competition(new)
    named = await repo.competitions_named(uow.session, new.sport_key, new.name_en)
    if not named:
        return await create_competition(uow, new, actor)
    found = named[0]
    start, end = min(found.start_date, new.start_date), max(found.end_date, new.end_date)
    if (start, end) == (found.start_date, found.end_date):
        return found
    await repo.set_competition_dates(uow.session, found.id, start, end)
    await _announce(uow, found.id, actor)
    return await get_competition(uow, found.id)


async def find_or_create_event(
    uow: UnitOfWork, competition_id: UUID, new: NewEvent, actor: Actor
) -> Event:
    """The competition's event for this discipline, category and round, or a new one."""
    found = await get_competition(uow, competition_id)
    category_id = await repo.category_id(uow.session, found.sport_key, new.category_key)
    if category_id is not None:
        existing = await repo.find_event(
            uow.session, competition_id, new.discipline_key, category_id, new.round
        )
        if existing is not None:
            return existing
    return await add_event(uow, competition_id, new, actor)


async def publish_result(
    uow: UnitOfWork, plugins: PluginRegistry, new: NewResult, actor: Actor
) -> Result:
    """Publish a result: checked again by its sport plug-in (rules can't be skipped by calling
    this directly), stored for good, and announced as ``result.published.v1``."""
    found = await repo.get_event(uow.session, new.event_id)
    if found is None:
        raise EventNotFoundError(f"no event {new.event_id}")
    sport = plugins.sport(found.sport_key)
    check_rank(new.rank)
    issues = sport.validate(new.payload, new.schema_version, found.discipline_key)
    if issues:
        raise InvalidResultError(issues)
    created = Result(
        id=new_id(),
        event_id=found.id,
        athlete_id=new.athlete_id,
        rank=new.rank,
        payload=new.payload,
        schema_version=new.schema_version,
        performance=sport.performance(new.payload, new.schema_version),
        status=ResultStatus.PUBLISHED,
        supersedes_id=None,
        source_document_id=await repo.source_document_for_url(uow.session, new.source_url),
        published_by=actor.id,
        published_at=datetime.now(UTC),
    )
    await repo.insert_result(uow.session, created)

    # Rankings this result can change; none for a result without a performance (DNF, DSQ).
    ranking_keys = []
    if created.performance is not None:
        ranking_keys.append(
            {
                "sport": found.sport_key,
                "discipline": found.discipline_key,
                "category": await repo.category_key(uow.session, found.category_id),
                "season": sport.season_of(found.event_date),
            }
        )
    payload = {
        "result_id": str(created.id),
        "competition_event_id": str(found.id),
        "sport_key": found.sport_key,
        "athlete_ids": [str(created.athlete_id)],
        "ranking_keys": ranking_keys,
    }
    await uow.record_event(new_event(RESULT_PUBLISHED, payload, actor), aggregate_id=created.id)
    return created


async def get_result(uow: UnitOfWork, result_id: UUID) -> Result | None:
    return await repo.get_result(uow.session, result_id)


async def ranking_inputs(
    uow: UnitOfWork, sport_key: str, discipline_key: str, category_key: str
) -> list[RankingInput]:
    """Every published result with a performance in this discipline and category, all seasons,
    oldest first. Retracted and superseded results are left out."""
    return await repo.ranking_inputs(uow.session, sport_key, discipline_key, category_key)


async def category_id_of(uow: UnitOfWork, sport_key: str, category_key: str) -> UUID:
    found = await repo.category_id(uow.session, sport_key, category_key)
    if found is None:
        raise UnknownInCatalogError(f"{sport_key} has no category {category_key!r}")
    return found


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
