"""The athletes module's public interface: register and update athletes, their names and their
affiliations. Other modules (curation, search, public API) call only these functions.

Every change other modules care about records ``athlete.updated.v1`` in the same unit of work.
"""

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

from abtal.modules.athletes import repository as repo
from abtal.modules.athletes.domain import (
    GOVERNORATES,
    KEEP,
    Affiliation,
    AliasKind,
    Athlete,
    AthleteChanges,
    AthleteGender,
    AthleteMergedError,
    AthleteNames,
    AthleteNotFoundError,
    AthletesError,
    AthleteStatus,
    ExternalIdTakenError,
    InvalidAthleteError,
    Keep,
    MergeSummary,
    NameLang,
    NameMatch,
    NewAthlete,
    Organization,
    OrganizationNotFoundError,
    OrganizationType,
    OverlappingAffiliationError,
    base_slug,
    check_birth_date,
    check_country,
    check_governorate,
    check_names,
    check_new_athlete,
    check_period,
)
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.names import normalize_name
from abtal.platform.unit_of_work import UnitOfWork

# The module's public interface: these functions and the types they take, return and raise.
# Other modules import only from here (import-linter), never from domain or repository.
__all__ = [
    "ATHLETE_MERGED",
    "ATHLETE_UPDATED",
    "GOVERNORATES",
    "KEEP",
    "Affiliation",
    "AliasKind",
    "Athlete",
    "AthleteChanges",
    "AthleteGender",
    "AthleteMergedError",
    "AthleteNames",
    "AthleteNotFoundError",
    "AthleteStatus",
    "AthletesError",
    "ExternalIdTakenError",
    "InvalidAthleteError",
    "MergeSummary",
    "NameLang",
    "NameMatch",
    "NewAthlete",
    "Organization",
    "OrganizationNotFoundError",
    "OrganizationType",
    "OverlappingAffiliationError",
    "add_affiliation",
    "add_alias",
    "affiliations",
    "alias_names",
    "athlete_by_external_id",
    "athlete_ids",
    "current_affiliations",
    "get_athlete",
    "get_athlete_by_slug",
    "link_external_id",
    "merge_athlete",
    "register_athlete",
    "register_organization",
    "similar_athletes",
    "update_athlete",
]

ATHLETE_UPDATED = "athlete.updated.v1"
ATHLETE_MERGED = "athlete.merged.v1"
SIMILAR_NAMES_LIMIT = 10


def _today() -> date:
    return datetime.now(UTC).date()


async def register_athlete(uow: UnitOfWork, new: NewAthlete, actor: Actor) -> Athlete:
    names = new.names.cleaned()
    check_new_athlete(NewAthlete(names, new.gender, new.birth_date, new.governorate), _today())
    athlete_id = new_id()
    created = Athlete(
        id=athlete_id,
        slug=await repo.free_slug(uow.session, base_slug(names, athlete_id)),
        names=names,
        gender=new.gender,
        birth_date=new.birth_date,
        governorate=new.governorate,
        photo_key=None,
        status=AthleteStatus.ACTIVE,
        merged_into_id=None,
    )
    await repo.insert_athlete(uow.session, created)
    await _add_name_aliases(uow, created)
    changed = ["name_ar", "name_en", "gender", "birth_date", "governorate", "aliases"]
    await _announce(uow, created.id, changed, actor)
    return created


async def update_athlete(
    uow: UnitOfWork, athlete_id: UUID, changes: AthleteChanges, actor: Actor
) -> Athlete:
    """Apply ``changes``. A renamed athlete keeps the old names as aliases, so they still match."""
    current = await _active(uow, athlete_id, for_update=True)
    names = current.names if isinstance(changes.names, Keep) else changes.names.cleaned()
    updated = Athlete(
        id=current.id,
        slug=current.slug,
        names=names,
        gender=current.gender if isinstance(changes.gender, Keep) else changes.gender,
        birth_date=current.birth_date
        if isinstance(changes.birth_date, Keep)
        else changes.birth_date,
        governorate=current.governorate
        if isinstance(changes.governorate, Keep)
        else changes.governorate,
        photo_key=current.photo_key if isinstance(changes.photo_key, Keep) else changes.photo_key,
        status=current.status,
        merged_into_id=current.merged_into_id,
    )
    check_names(updated.names)
    check_birth_date(updated.birth_date, _today())
    check_governorate(updated.governorate)

    changed = []
    if updated.names.full_ar != current.names.full_ar:
        changed.append("name_ar")
    if updated.names.full_en != current.names.full_en:
        changed.append("name_en")
    for field in ("gender", "birth_date", "governorate"):
        if getattr(updated, field) != getattr(current, field):
            changed.append(field)
    if updated.photo_key != current.photo_key:
        changed.append("photo")
    if not changed:
        return current
    await repo.save_athlete(uow.session, updated)
    if await _add_name_aliases(uow, updated):
        changed.append("aliases")
    await _announce(uow, athlete_id, changed, actor)
    return updated


async def add_alias(
    uow: UnitOfWork, athlete_id: UUID, name: str, *, lang: NameLang, kind: AliasKind, actor: Actor
) -> bool:
    """Record another name the athlete is known by; False if it was already known."""
    await _active(uow, athlete_id)
    normalized = normalize_name(name)
    if not normalized:
        return False
    added = await repo.add_alias(
        uow.session,
        athlete_id,
        name=" ".join(name.split()),
        lang=lang,
        kind=kind,
        normalized=normalized,
    )
    if added:
        await _announce(uow, athlete_id, ["aliases"], actor)
    return added


async def link_external_id(
    uow: UnitOfWork, athlete_id: UUID, source_key: str, external_id: str
) -> None:
    """Remember that a source's ID (a UIPM licence number...) means this athlete.

    Linking the same ID again is fine; an ID already linked to someone else raises
    ExternalIdTakenError.
    """
    await _active(uow, athlete_id)
    owner = await repo.link_external_id(uow.session, athlete_id, source_key, external_id)
    if owner != athlete_id:
        raise ExternalIdTakenError(source_key, external_id, owner)


async def merge_athlete(
    uow: UnitOfWork, from_athlete_id: UUID, into_athlete_id: UUID, actor: Actor
) -> MergeSummary:
    """Fold a duplicate record into the athlete who stays (FR-3, US-13), in the caller's
    transaction. The survivor takes the duplicate's source IDs, every name it is known by, its
    affiliations that don't clash with the survivor's own (the survivor's win), and any detail the
    survivor lacks (date of birth, governorate, photo, a name in the other language). The
    duplicate becomes ``merged``: its address redirects to the survivor. Its results are the
    competitions module's to move. Records ``athlete.merged.v1``."""
    if from_athlete_id == into_athlete_id:
        raise InvalidAthleteError("into_athlete_id", "an athlete can't be merged into themselves")
    first, second = sorted((from_athlete_id, into_athlete_id))  # lock in one order: no deadlock
    locked = {
        first: await _active(uow, first, for_update=True),
        second: await _active(uow, second, for_update=True),
    }
    duplicate, survivor = locked[from_athlete_id], locked[into_athlete_id]
    if duplicate.gender is not survivor.gender:
        raise InvalidAthleteError(
            "into_athlete_id", "the two athletes have different genders: not the same person"
        )

    external_ids = await repo.move_external_ids(uow.session, duplicate.id, survivor.id)
    await repo.copy_aliases(uow.session, duplicate.id, survivor.id)
    for name, lang in duplicate.names.full_names():
        await repo.add_alias(
            uow.session,
            survivor.id,
            name=name,
            lang=lang,
            kind=AliasKind.SPELLING,
            normalized=normalize_name(name),
        )
    kept = await repo.affiliations(uow.session, survivor.id)
    moved_affiliations, dropped = 0, []
    for item in await repo.affiliations(uow.session, duplicate.id):
        if any(item.clashes_with(other) for other in kept):
            await repo.delete_affiliation(uow.session, item.id)
            dropped.append(item.id)
        else:
            await repo.move_affiliation(uow.session, item.id, survivor.id)
            moved_affiliations += 1

    filled = replace(
        survivor,
        names=survivor.names.filled_from(duplicate.names),
        birth_date=survivor.birth_date or duplicate.birth_date,
        governorate=survivor.governorate or duplicate.governorate,
        photo_key=survivor.photo_key or duplicate.photo_key,
    )
    if filled != survivor:
        await repo.save_athlete(uow.session, filled)
    await repo.save_athlete(
        uow.session,
        replace(duplicate, status=AthleteStatus.MERGED, merged_into_id=survivor.id),
    )
    payload = {"from_athlete_id": str(duplicate.id), "into_athlete_id": str(survivor.id)}
    await uow.record_event(new_event(ATHLETE_MERGED, payload, actor), aggregate_id=survivor.id)
    return MergeSummary(external_ids, moved_affiliations, tuple(dropped))


async def athlete_by_external_id(uow: UnitOfWork, source_key: str, external_id: str) -> UUID | None:
    return await repo.athlete_by_external_id(uow.session, source_key, external_id)


async def get_athlete(uow: UnitOfWork, athlete_id: UUID) -> Athlete:
    found = await repo.get_athlete(uow.session, athlete_id)
    if found is None:
        raise AthleteNotFoundError(f"no athlete {athlete_id}")
    return found


async def get_athlete_by_slug(uow: UnitOfWork, slug: str) -> Athlete:
    found = await repo.get_athlete_by_slug(uow.session, slug)
    if found is None:
        raise AthleteNotFoundError(f"no athlete with slug {slug!r}")
    return found


async def similar_athletes(
    uow: UnitOfWork, name: str, limit: int = SIMILAR_NAMES_LIMIT
) -> list[NameMatch]:
    """Athletes whose names look like ``name``, closest first: candidates for matching."""
    normalized = normalize_name(name)
    return await repo.similar_names(uow.session, normalized, limit) if normalized else []


async def register_organization(
    uow: UnitOfWork, type_: OrganizationType, name_ar: str, name_en: str, country: str = "EGY"
) -> Organization:
    check_country(country)
    created = Organization(
        new_id(), type_, " ".join(name_ar.split()), " ".join(name_en.split()), country
    )
    await repo.insert_organization(uow.session, created)
    return created


async def add_affiliation(
    uow: UnitOfWork,
    athlete_id: UUID,
    *,
    organization_id: UUID,
    sport_key: str,
    valid_from: date,
    valid_to: date | None,
    actor: Actor,
) -> Affiliation:
    """The athlete belongs to the organization for this sport and period.

    Raises OverlappingAffiliationError if they already have a club (or national team...) for the
    sport in an overlapping period: end the old one first.
    """
    await _active(uow, athlete_id)
    found = await repo.get_organization(uow.session, organization_id)
    if found is None:
        raise OrganizationNotFoundError(f"no organization {organization_id}")
    check_period(valid_from, valid_to)
    created = Affiliation(
        new_id(), athlete_id, organization_id, found.type, sport_key, valid_from, valid_to
    )
    await repo.insert_affiliation(uow.session, created)
    await _announce(uow, athlete_id, ["affiliations"], actor)
    return created


async def affiliations(uow: UnitOfWork, athlete_id: UUID) -> list[Affiliation]:
    return await repo.affiliations(uow.session, athlete_id)


async def _active(uow: UnitOfWork, athlete_id: UUID, *, for_update: bool = False) -> Athlete:
    found = await repo.get_athlete(uow.session, athlete_id, for_update=for_update)
    if found is None:
        raise AthleteNotFoundError(f"no athlete {athlete_id}")
    if found.status is AthleteStatus.MERGED:
        raise AthleteMergedError(f"athlete {athlete_id} was merged into {found.merged_into_id}")
    return found


async def _add_name_aliases(uow: UnitOfWork, item: Athlete) -> bool:
    added = False
    for name, lang in item.names.full_names():
        added |= await repo.add_alias(
            uow.session,
            item.id,
            name=name,
            lang=lang,
            kind=AliasKind.SPELLING,
            normalized=normalize_name(name),
        )
    return added


async def _announce(
    uow: UnitOfWork, athlete_id: UUID, changed_fields: list[str], actor: Actor
) -> None:
    payload = {"athlete_id": str(athlete_id), "changed_fields": changed_fields}
    await uow.record_event(new_event(ATHLETE_UPDATED, payload, actor), aggregate_id=athlete_id)


async def current_affiliations(
    uow: UnitOfWork, athlete_id: UUID, on: date
) -> list[tuple[Affiliation, Organization]]:
    """The athlete's affiliations valid on ``on``, each with its club or team."""
    found = []
    for item in await repo.affiliations(uow.session, athlete_id):
        if item.valid_from <= on and (item.valid_to is None or on <= item.valid_to):
            organization = await repo.get_organization(uow.session, item.organization_id)
            if organization is not None:
                found.append((item, organization))
    return found


async def alias_names(uow: UnitOfWork, athlete_id: UUID) -> list[str]:
    """Every name the athlete is known by besides their own: spellings, sources, confirmed
    transliterations."""
    return [row["name"] for row in await repo.aliases(uow.session, athlete_id)]


async def athlete_ids(
    uow: UnitOfWork, *, after: UUID | None = None, limit: int = 500
) -> list[UUID]:
    return await repo.athlete_ids(uow.session, after=after, limit=limit)
