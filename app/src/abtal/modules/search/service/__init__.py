"""The search module's public interface (ADR-006): keep the athletes index in step with Postgres,
and search it.

The index is a projection: ``index_athlete`` rebuilds one athlete's document from the athletes
and competitions services (names, aliases, sports with published results, current clubs), and
``reindex_all`` rebuilds them all. The worker calls ``index_athlete`` on events; ``abtal reindex``
calls ``reindex_all`` after a restore or a change to the document's shape.
"""

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

import structlog

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.search.domain import (
    ATHLETES_INDEX,
    athlete_document,
    filter_expression,
    index_settings,
    normalize_query,
)
from abtal.modules.search.repository import MeiliClient, SearchUnavailableError
from abtal.platform.unit_of_work import UnitOfWork

__all__ = [
    "AthleteHit",
    "MeiliClient",
    "SearchUnavailableError",
    "athletes_to_index",
    "ensure_ready",
    "index_athlete",
    "reindex_all",
    "search_athletes",
]

REINDEX_BATCH = 200

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class AthleteHit:
    id: UUID
    slug: str
    name_ar: str | None
    name_en: str | None
    gender: str
    sports: tuple[str, ...]


async def ensure_ready(meili: MeiliClient) -> None:
    """Create the athletes index if needed and apply its settings (synonyms included)."""
    await meili.ensure_index(ATHLETES_INDEX, index_settings())


async def _document(uow: UnitOfWork, athlete_id: UUID) -> dict[str, object] | None:
    try:
        found = await athletes.get_athlete(uow, athlete_id)
    except athletes.AthleteNotFoundError:
        return None
    if found.status is not athletes.AthleteStatus.ACTIVE:
        return None  # merged: their results now belong to the athlete they were merged into
    results = await competitions.athlete_results(uow, athlete_id)
    ages = await competitions.age_groups_of(uow, [event.category_id for _r, event, _c in results])
    clubs = await athletes.current_affiliations(uow, athlete_id, datetime.now(UTC).date())
    return athlete_document(
        athlete_id=found.id,
        slug=found.slug,
        name_ar=found.names.full_ar,
        name_en=found.names.full_en,
        gender=found.gender.value,
        governorate=found.governorate,
        sports=[event.sport_key for _r, event, _c in results] + [a.sport_key for a, _o in clubs],
        club_ids=[organization.id for _a, organization in clubs],
        aliases=await athletes.alias_names(uow, athlete_id),
        age_groups=ages.values(),
    ).to_json()


async def index_athlete(uow: UnitOfWork, meili: MeiliClient, athlete_id: UUID) -> bool:
    """Put the athlete's current document in the index, or take it out (merged or gone).
    True when the athlete is searchable afterwards."""
    document = await _document(uow, athlete_id)
    if document is None:
        await meili.delete(ATHLETES_INDEX, str(athlete_id))
        return False
    await meili.upsert(ATHLETES_INDEX, [document])
    return True


async def reindex_all(uow: UnitOfWork, meili: MeiliClient) -> int:
    """Rebuild the whole athletes index from Postgres; the number of athletes indexed."""
    await ensure_ready(meili)
    await meili.delete_all(ATHLETES_INDEX)
    count = 0
    after: UUID | None = None
    while ids := await athletes.athlete_ids(uow, after=after, limit=REINDEX_BATCH):
        documents = [d for d in [await _document(uow, i) for i in ids] if d is not None]
        await meili.upsert(ATHLETES_INDEX, documents)
        count += len(documents)
        after = ids[-1]
    logger.info("search.reindexed", athletes=count)
    return count


def athletes_to_index(payload: dict[str, object]) -> list[UUID]:
    """The athletes an event changes in search: ``athlete_id`` or ``athlete_ids``."""
    found: list[UUID] = []
    single = payload.get("athlete_id")
    if isinstance(single, str):
        found.append(UUID(single))
    many = payload.get("athlete_ids")
    if isinstance(many, list):
        found.extend(UUID(str(i)) for i in many)
    for key in ("from_athlete_id", "into_athlete_id"):  # athlete.merged.v1, when it exists
        value = payload.get(key)
        if isinstance(value, str):
            found.append(UUID(value))
    return list(dict.fromkeys(found))


async def search_athletes(
    meili: MeiliClient,
    query: str,
    *,
    sport: str | None = None,
    gender: str | None = None,
    governorate: str | None = None,
    club_id: UUID | None = None,
    age_group: str | None = None,
    limit: int = 20,
    offset: int = 0,
) -> tuple[list[AthleteHit], int]:
    """Athletes matching ``query`` (any language, any common spelling), best first, and the
    estimated total. An empty query lists athletes by the filters alone."""
    hits, total = await meili.search(
        ATHLETES_INDEX,
        normalize_query(query),
        filters=filter_expression(
            sport=sport,
            gender=gender,
            governorate=governorate,
            club_id=club_id,
            age_group=age_group,
        ),
        limit=limit,
        offset=offset,
    )
    return [
        AthleteHit(
            id=UUID(hit["id"]),
            slug=hit["slug"],
            name_ar=hit.get("name_ar"),
            name_en=hit.get("name_en"),
            gender=hit["gender"],
            sports=tuple(hit.get("sports") or ()),
        )
        for hit in hits
    ], total
