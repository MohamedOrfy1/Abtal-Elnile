"""Athletes storage: tables and queries. Rows in, domain objects out.

The database holds the rules a bug in a service must never break: unique slugs and external IDs,
one alias per normalized name, a merged athlete pointing at its survivor, and affiliations that
never overlap for the same athlete, sport and kind of organization (exclusion constraint).
"""

from typing import Any
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    RowMapping,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    literal,
    literal_column,
    or_,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import ExcludeConstraint, insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.modules.athletes.domain import (
    Affiliation,
    AliasKind,
    Athlete,
    AthleteGender,
    AthleteNames,
    AthleteStatus,
    NameLang,
    NameMatch,
    Organization,
    OrganizationType,
    OverlappingAffiliationError,
)
from abtal.platform.db import EXCLUSION_VIOLATION, metadata, timestamps, violates

athlete = Table(
    "athlete",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("slug", Text, nullable=False, unique=True),
    Column("given_name_ar", Text),
    Column("family_name_ar", Text),
    Column("given_name_en", Text),
    Column("family_name_en", Text),
    Column("gender", Text, nullable=False),
    Column("birth_date", Date),
    Column("governorate", Text),
    Column("photo_key", Text),
    Column("status", Text, nullable=False, server_default="active"),
    Column("merged_into_id", Uuid, ForeignKey("athlete.id")),
    *timestamps(),
    CheckConstraint("gender IN ('m', 'f')", name="gender"),
    CheckConstraint("status IN ('active', 'merged')", name="status"),
    CheckConstraint(
        "(status = 'merged') = (merged_into_id IS NOT NULL)", name="merged_has_survivor"
    ),
    CheckConstraint(
        "(given_name_ar IS NOT NULL AND family_name_ar IS NOT NULL)"
        " OR (given_name_en IS NOT NULL AND family_name_en IS NOT NULL)",
        name="has_a_full_name",
    ),
)

athlete_alias = Table(
    "athlete_alias",
    metadata,
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), primary_key=True),
    Column("normalized", Text, primary_key=True),
    Column("name", Text, nullable=False),
    Column("lang", Text, nullable=False),
    Column("kind", Text, nullable=False),
    *timestamps(),
    CheckConstraint("lang IN ('ar', 'en')", name="lang"),
    CheckConstraint("kind IN ('spelling', 'transliteration', 'source')", name="kind"),
    # Fuzzy name matching (pg_trgm): "who might this imported athlete be?"
    Index(
        "ix_athlete_alias_normalized_trgm",
        "normalized",
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    ),
)

athlete_external_id = Table(
    "athlete_external_id",
    metadata,
    Column("source_key", Text, primary_key=True),
    Column("external_id", Text, primary_key=True),
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), nullable=False, index=True),
    *timestamps(),
)

organization = Table(
    "organization",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("type", Text, nullable=False),
    Column("name_ar", Text, nullable=False),
    Column("name_en", Text, nullable=False),
    Column("country", Text, nullable=False),
    *timestamps(),
    CheckConstraint("type IN ('club', 'national_team', 'federation')", name="type"),
    CheckConstraint("country ~ '^[A-Z]{3}$'", name="country_code"),
    UniqueConstraint("id", "type"),  # lets affiliation copy the type and keep it honest
)

affiliation = Table(
    "affiliation",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), nullable=False, index=True),
    Column("organization_id", Uuid, nullable=False),
    Column("organization_type", Text, nullable=False),
    Column("sport_key", Text, nullable=False),
    Column("valid_from", Date, nullable=False),
    Column("valid_to", Date),
    *timestamps(),
    ForeignKeyConstraint(
        ["organization_id", "organization_type"],
        ["organization.id", "organization.type"],
        name="fk_affiliation_organization",
    ),
    CheckConstraint("valid_to IS NULL OR valid_to > valid_from", name="period"),
)
affiliation.append_constraint(
    ExcludeConstraint(
        (affiliation.c.athlete_id, "="),
        (affiliation.c.sport_key, "="),
        (affiliation.c.organization_type, "="),
        (
            func.daterange(
                affiliation.c.valid_from, affiliation.c.valid_to, literal_column("'[)'")
            ),
            "&&",
        ),
        using="gist",
        name="ex_affiliation_no_overlap",
    )
)


# ---------------------------------------------------------------- athletes


def _athlete(row: RowMapping) -> Athlete:
    return Athlete(
        id=row["id"],
        slug=row["slug"],
        names=AthleteNames(
            row["given_name_ar"], row["family_name_ar"], row["given_name_en"], row["family_name_en"]
        ),
        gender=AthleteGender(row["gender"]),
        birth_date=row["birth_date"],
        governorate=row["governorate"],
        photo_key=row["photo_key"],
        status=AthleteStatus(row["status"]),
        merged_into_id=row["merged_into_id"],
    )


def _athlete_values(item: Athlete) -> dict[str, Any]:
    return {
        "id": item.id,
        "slug": item.slug,
        "given_name_ar": item.names.given_ar,
        "family_name_ar": item.names.family_ar,
        "given_name_en": item.names.given_en,
        "family_name_en": item.names.family_en,
        "gender": item.gender.value,
        "birth_date": item.birth_date,
        "governorate": item.governorate,
        "photo_key": item.photo_key,
        "status": item.status.value,
        "merged_into_id": item.merged_into_id,
    }


async def free_slug(session: AsyncSession, base: str) -> str:
    """``base``, or ``base-2``, ``base-3``... whichever is not taken yet."""
    taken = set(
        await session.scalars(
            select(athlete.c.slug).where(
                or_(athlete.c.slug == base, athlete.c.slug.startswith(f"{base}-"))
            )
        )
    )
    if base not in taken:
        return base
    return next(f"{base}-{n}" for n in range(2, len(taken) + 3) if f"{base}-{n}" not in taken)


async def insert_athlete(session: AsyncSession, item: Athlete) -> None:
    await session.execute(athlete.insert().values(_athlete_values(item)))


async def get_athlete(
    session: AsyncSession, athlete_id: UUID, *, for_update: bool = False
) -> Athlete | None:
    query = select(athlete).where(athlete.c.id == athlete_id)
    row = (
        (await session.execute(query.with_for_update() if for_update else query)).mappings().first()
    )
    return _athlete(row) if row else None


async def get_athlete_by_slug(session: AsyncSession, slug: str) -> Athlete | None:
    row = (await session.execute(select(athlete).where(athlete.c.slug == slug))).mappings().first()
    return _athlete(row) if row else None


async def save_athlete(session: AsyncSession, item: Athlete) -> None:
    values = _athlete_values(item)
    del values["id"]
    await session.execute(
        update(athlete).where(athlete.c.id == item.id).values(**values, updated_at=func.now())
    )


# ---------------------------------------------------------------- aliases and external IDs


async def add_alias(
    session: AsyncSession,
    athlete_id: UUID,
    *,
    name: str,
    lang: NameLang,
    kind: AliasKind,
    normalized: str,
) -> bool:
    """Record a name the athlete is known by; False if that normalized form is already there."""
    added = await session.execute(
        insert(athlete_alias)
        .values(
            athlete_id=athlete_id,
            normalized=normalized,
            name=name,
            lang=lang.value,
            kind=kind.value,
        )
        .on_conflict_do_nothing()
        .returning(athlete_alias.c.normalized)
    )
    return added.first() is not None


async def aliases(session: AsyncSession, athlete_id: UUID) -> list[RowMapping]:
    rows = await session.execute(
        select(
            athlete_alias.c.name,
            athlete_alias.c.lang,
            athlete_alias.c.kind,
            athlete_alias.c.normalized,
        )
        .where(athlete_alias.c.athlete_id == athlete_id)
        .order_by(athlete_alias.c.normalized)
    )
    return list(rows.mappings())


async def similar_names(session: AsyncSession, normalized: str, limit: int) -> list[NameMatch]:
    """Athletes with an alias close to ``normalized`` (pg_trgm), most similar first."""
    score = func.max(func.similarity(athlete_alias.c.normalized, normalized)).label("score")
    rows = await session.execute(
        select(athlete_alias.c.athlete_id, score)
        .where(athlete_alias.c.normalized.op("%")(normalized))
        .group_by(athlete_alias.c.athlete_id)
        .order_by(score.desc(), athlete_alias.c.athlete_id)
        .limit(limit)
    )
    return [NameMatch(row.athlete_id, float(row.score)) for row in rows]


async def link_external_id(
    session: AsyncSession, athlete_id: UUID, source_key: str, external_id: str
) -> UUID:
    """Link a source's ID to the athlete; returns whoever owns it now (maybe someone else)."""
    await session.execute(
        insert(athlete_external_id)
        .values(source_key=source_key, external_id=external_id, athlete_id=athlete_id)
        .on_conflict_do_nothing()
    )
    owner = await athlete_by_external_id(session, source_key, external_id)
    if owner is None:  # inserted or already there, so only a concurrent delete gets here
        msg = f"external ID {source_key}:{external_id} vanished while linking it"
        raise RuntimeError(msg)
    return owner


async def athlete_by_external_id(
    session: AsyncSession, source_key: str, external_id: str
) -> UUID | None:
    owner: UUID | None = await session.scalar(
        select(athlete_external_id.c.athlete_id).where(
            athlete_external_id.c.source_key == source_key,
            athlete_external_id.c.external_id == external_id,
        )
    )
    return owner


# ---------------------------------------------------------------- organizations and affiliations


async def insert_organization(session: AsyncSession, item: Organization) -> None:
    await session.execute(
        organization.insert().values(
            id=item.id,
            type=item.type.value,
            name_ar=item.name_ar,
            name_en=item.name_en,
            country=item.country,
        )
    )


async def get_organization(session: AsyncSession, organization_id: UUID) -> Organization | None:
    row = (
        (await session.execute(select(organization).where(organization.c.id == organization_id)))
        .mappings()
        .first()
    )
    if row is None:
        return None
    return Organization(
        row["id"], OrganizationType(row["type"]), row["name_ar"], row["name_en"], row["country"]
    )


async def insert_affiliation(session: AsyncSession, item: Affiliation) -> None:
    try:
        async with session.begin_nested():  # a refused row must not poison the caller's transaction
            await session.execute(
                affiliation.insert().values(
                    id=item.id,
                    athlete_id=item.athlete_id,
                    organization_id=item.organization_id,
                    organization_type=item.organization_type.value,
                    sport_key=item.sport_key,
                    valid_from=item.valid_from,
                    valid_to=item.valid_to,
                )
            )
    except IntegrityError as error:
        if violates(error, EXCLUSION_VIOLATION, "ex_affiliation_no_overlap"):
            raise OverlappingAffiliationError(
                f"the athlete already has a {item.organization_type.value} for {item.sport_key} "
                f"in that period"
            ) from error
        raise


async def affiliations(session: AsyncSession, athlete_id: UUID) -> list[Affiliation]:
    rows = await session.execute(
        select(affiliation)
        .where(affiliation.c.athlete_id == athlete_id)
        .order_by(affiliation.c.valid_from)
    )
    return [
        Affiliation(
            row["id"],
            row["athlete_id"],
            row["organization_id"],
            OrganizationType(row["organization_type"]),
            row["sport_key"],
            row["valid_from"],
            row["valid_to"],
        )
        for row in rows.mappings()
    ]


# ---------------------------------------------------------------- merging


async def move_external_ids(session: AsyncSession, from_id: UUID, into_id: UUID) -> int:
    moved = await session.execute(
        update(athlete_external_id)
        .where(athlete_external_id.c.athlete_id == from_id)
        .values(athlete_id=into_id, updated_at=func.now())
    )
    return int(moved.rowcount or 0)  # type: ignore[attr-defined]


async def copy_aliases(session: AsyncSession, from_id: UUID, into_id: UUID) -> None:
    """Every name ``from_id`` is known by becomes one ``into_id`` is known by too."""
    await session.execute(
        insert(athlete_alias)
        .from_select(
            ["athlete_id", "normalized", "name", "lang", "kind"],
            select(
                literal(into_id, type_=Uuid),
                athlete_alias.c.normalized,
                athlete_alias.c.name,
                athlete_alias.c.lang,
                athlete_alias.c.kind,
            ).where(athlete_alias.c.athlete_id == from_id),
        )
        .on_conflict_do_nothing()
    )


async def move_affiliation(session: AsyncSession, affiliation_id: UUID, into_id: UUID) -> None:
    await session.execute(
        update(affiliation)
        .where(affiliation.c.id == affiliation_id)
        .values(athlete_id=into_id, updated_at=func.now())
    )


async def delete_affiliation(session: AsyncSession, affiliation_id: UUID) -> None:
    await session.execute(affiliation.delete().where(affiliation.c.id == affiliation_id))


async def athlete_ids(session: AsyncSession, *, after: UUID | None, limit: int) -> list[UUID]:
    """Active athletes' IDs in ID order, ``limit`` after ``after``: for rebuilding projections."""
    query = (
        select(athlete.c.id)
        .where(athlete.c.status == AthleteStatus.ACTIVE.value)
        .order_by(athlete.c.id)
        .limit(limit)
    )
    if after is not None:
        query = query.where(athlete.c.id > after)
    return list(await session.scalars(query))
