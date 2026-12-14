"""The competitions module's public interface: the sport catalog, competitions, their events, and
published results.

Every change other modules care about records an event in the same unit of work:
``competition.updated.v1`` for competitions and events, ``result.published.v1`` for results.
Who may publish is the caller's business (the curation module lets only editors).
"""

from collections.abc import Iterable
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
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
    ResultCorrection,
    ResultNotFoundError,
    ResultNotPublishedError,
    ResultStatus,
    Round,
    SourceSnapshot,
    UnknownInCatalogError,
    check_event_date,
    check_new_competition,
    check_rank,
)
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.unit_of_work import UnitOfWork
from abtal.sports.contracts import RankingInput, SportPlugin, ValidationIssue
from abtal.sports.registry import PluginRegistry

# The module's public interface: these functions and the types they take, return and raise.
# Other modules import only from here (import-linter), never from domain or repository.
__all__ = [
    "COMPETITION_UPDATED",
    "RESULT_CORRECTED",
    "RESULT_PUBLISHED",
    "RESULT_RETRACTED",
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
    "ResultCorrection",
    "ResultNotFoundError",
    "ResultNotPublishedError",
    "ResultStatus",
    "Round",
    "SourceSnapshot",
    "UnknownInCatalogError",
    "add_event",
    "age_groups_of",
    "athlete_results",
    "category_id_of",
    "category_key_of",
    "correct_result",
    "create_competition",
    "event_results",
    "events_of",
    "find_or_create_competition",
    "find_or_create_event",
    "get_competition",
    "get_event",
    "get_result",
    "list_competitions",
    "publish_result",
    "ranking_inputs",
    "reassign_results",
    "record_snapshot",
    "retract_result",
    "source_url_of",
    "sport_name",
    "superseded_by",
    "sync_catalog",
]

COMPETITION_UPDATED = "competition.updated.v1"
RESULT_PUBLISHED = "result.published.v1"
RESULT_CORRECTED = "result.corrected.v1"
RESULT_RETRACTED = "result.retracted.v1"

# Display names for the catalog's sport rows; a sport without one shows its key.
SPORT_NAMES = {
    "squash": ("إسكواش", "Squash"),
    "swimming": ("سباحة", "Swimming"),
    "fencing": ("مبارزة", "Fencing"),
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


async def record_snapshot(uow: UnitOfWork, snapshot: SourceSnapshot) -> UUID:
    """The source document for a page an adapter fetched and stored; the same stored copy is
    always the same document. Results read from the page point to it when published."""
    return await repo.snapshot_document(uow.session, snapshot)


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
        source_document_id=new.source_document_id
        or await repo.source_document_for_url(uow.session, new.source_url),
        published_by=actor.id,
        published_at=datetime.now(UTC),
    )
    await repo.insert_result(uow.session, created)

    ranking_keys = await _ranking_keys(uow, sport, found, created.performance is not None)
    payload = {
        "result_id": str(created.id),
        "competition_event_id": str(found.id),
        "sport_key": found.sport_key,
        "athlete_ids": [str(created.athlete_id)],
        "ranking_keys": ranking_keys,
    }
    await uow.record_event(new_event(RESULT_PUBLISHED, payload, actor), aggregate_id=created.id)
    return created


async def correct_result(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    result_id: UUID,
    correction: ResultCorrection,
    actor: Actor,
) -> Result:
    """Publish ``correction`` as a new result that supersedes the old one (CLAUDE.md invariant:
    published results are immutable). Records ``result.corrected.v1``."""
    old = await _published(uow, result_id)
    found = await repo.get_event(uow.session, old.event_id)
    if found is None:  # the foreign key makes this impossible
        raise EventNotFoundError(f"no event {old.event_id}")
    sport = plugins.sport(found.sport_key)
    check_rank(correction.rank)
    issues = sport.validate(correction.payload, old.schema_version, found.discipline_key)
    if issues:
        raise InvalidResultError(issues)
    source_document_id = (
        old.source_document_id
        if correction.source_url is None
        else await repo.source_document_for_url(uow.session, correction.source_url)
    )
    if (correction.rank, correction.payload, source_document_id) == (
        old.rank,
        old.payload,
        old.source_document_id,
    ):
        raise InvalidResultError(
            [ValidationIssue("", "a correction must change the rank, the payload or the source")]
        )
    corrected = Result(
        id=new_id(),
        event_id=old.event_id,
        athlete_id=old.athlete_id,
        rank=correction.rank,
        payload=correction.payload,
        schema_version=old.schema_version,
        performance=sport.performance(correction.payload, old.schema_version),
        status=ResultStatus.PUBLISHED,
        supersedes_id=old.id,
        source_document_id=source_document_id,
        published_by=actor.id,
        published_at=datetime.now(UTC),
    )
    await repo.set_result_status(uow.session, old.id, ResultStatus.SUPERSEDED)
    await repo.insert_result(uow.session, corrected)
    had_performance = old.performance is not None or corrected.performance is not None
    payload = {
        "old_result_id": str(old.id),
        "new_result_id": str(corrected.id),
        "athlete_ids": [str(corrected.athlete_id)],
        "ranking_keys": await _ranking_keys(uow, sport, found, had_performance),
    }
    await uow.record_event(new_event(RESULT_CORRECTED, payload, actor), aggregate_id=corrected.id)
    return corrected


async def reassign_results(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    from_athlete_id: UUID,
    into_athlete_id: UUID,
    actor: Actor,
) -> list[UUID]:
    """Publish each of ``from_athlete_id``'s results again as ``into_athlete_id``'s, superseding
    the old ones, for an athlete merge (domain model: a merged athlete has no results of its own).
    Published results never change, so this is a correction of who the result belongs to. Each
    records ``result.corrected.v1`` naming both athletes. Returns the new results' IDs."""
    moved = []
    for old, found, _ in await repo.published_results_of_athlete(uow.session, from_athlete_id):
        locked = await _published(uow, old.id)
        sport = plugins.sport(found.sport_key)
        corrected = replace(
            locked,
            id=new_id(),
            athlete_id=into_athlete_id,
            supersedes_id=locked.id,
            published_by=actor.id,
            published_at=datetime.now(UTC),
        )
        await repo.set_result_status(uow.session, locked.id, ResultStatus.SUPERSEDED)
        await repo.insert_result(uow.session, corrected)
        payload = {
            "old_result_id": str(locked.id),
            "new_result_id": str(corrected.id),
            "athlete_ids": [str(from_athlete_id), str(into_athlete_id)],
            "ranking_keys": await _ranking_keys(uow, sport, found, locked.performance is not None),
        }
        await uow.record_event(
            new_event(RESULT_CORRECTED, payload, actor), aggregate_id=corrected.id
        )
        moved.append(corrected.id)
    return moved


async def retract_result(
    uow: UnitOfWork, plugins: PluginRegistry, result_id: UUID, reason: str, actor: Actor
) -> Result:
    """Withdraw a published result for good, with the reason. Records ``result.retracted.v1``."""
    reason = " ".join(reason.split())
    if not reason:
        raise InvalidResultError([ValidationIssue("/reason", "say why the result is retracted")])
    old = await _published(uow, result_id)
    found = await repo.get_event(uow.session, old.event_id)
    if found is None:  # the foreign key makes this impossible
        raise EventNotFoundError(f"no event {old.event_id}")
    await repo.set_result_status(
        uow.session, old.id, ResultStatus.RETRACTED, retraction_reason=reason
    )
    payload = {
        "result_id": str(old.id),
        "athlete_ids": [str(old.athlete_id)],
        "ranking_keys": await _ranking_keys(
            uow, plugins.sport(found.sport_key), found, old.performance is not None
        ),
        "reason": reason,
    }
    await uow.record_event(new_event(RESULT_RETRACTED, payload, actor), aggregate_id=old.id)
    return replace(old, status=ResultStatus.RETRACTED, retraction_reason=reason)


async def get_result(uow: UnitOfWork, result_id: UUID) -> Result | None:
    return await repo.get_result(uow.session, result_id)


# ---------------------------------------------------------------- public reads


async def list_competitions(
    uow: UnitOfWork,
    *,
    sport_key: str | None = None,
    level: CompetitionLevel | None = None,
    country: str | None = None,
    limit: int,
    after: UUID | None = None,
) -> list[Competition]:
    return await repo.list_competitions(
        uow.session,
        sport_key=sport_key,
        level=level.value if level else None,
        country=country,
        limit=limit,
        after=after,
    )


async def get_event(uow: UnitOfWork, event_id: UUID) -> Event:
    found = await repo.get_event(uow.session, event_id)
    if found is None:
        raise EventNotFoundError(f"no event {event_id}")
    return found


async def event_results(uow: UnitOfWork, event_id: UUID) -> list[Result]:
    """The event's published results; superseded and retracted ones are history, not placings."""
    return await repo.published_results_of_event(uow.session, event_id)


async def athlete_results(
    uow: UnitOfWork, athlete_id: UUID
) -> list[tuple[Result, Event, Competition]]:
    """The athlete's published results, newest first, with their events and competitions."""
    return await repo.published_results_of_athlete(uow.session, athlete_id)


async def age_groups_of(uow: UnitOfWork, category_ids: Iterable[UUID]) -> dict[UUID, str]:
    """Each category's age group ("senior", "u19", "junior"...), as its sport plug-in names it."""
    return await repo.age_groups(uow.session, category_ids)


async def superseded_by(uow: UnitOfWork, result_id: UUID) -> UUID | None:
    return await repo.superseded_by(uow.session, result_id)


async def source_url_of(uow: UnitOfWork, document_id: UUID) -> str | None:
    return await repo.source_url_of(uow.session, document_id)


async def category_key_of(uow: UnitOfWork, category_id: UUID) -> str:
    return await repo.category_key(uow.session, category_id)


async def _published(uow: UnitOfWork, result_id: UUID) -> Result:
    """The result, locked for this transaction; only a published one can change state."""
    found = await repo.get_result(uow.session, result_id, for_update=True)
    if found is None:
        raise ResultNotFoundError(f"no result {result_id}")
    if found.status is not ResultStatus.PUBLISHED:
        raise ResultNotPublishedError(
            f"result {result_id} is {found.status.value}: only a published result can change"
        )
    return found


async def _ranking_keys(
    uow: UnitOfWork, sport: SportPlugin, found: Event, has_performance: bool
) -> list[dict[str, Any]]:
    """The rankings a result in ``found`` can change; none when it has no performance (DNF)."""
    if not has_performance:
        return []
    return [
        {
            "sport": found.sport_key,
            "discipline": found.discipline_key,
            "category": await repo.category_key(uow.session, found.category_id),
            "season": sport.season_of(found.event_date),
        }
    ]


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


def sport_name(sport_key: str) -> tuple[str, str]:
    """The sport's name in Arabic and English, as the catalog keeps it."""
    return SPORT_NAMES.get(sport_key, (sport_key, sport_key.replace("_", " ").title()))
