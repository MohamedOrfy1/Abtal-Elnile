"""The athletes module against real Postgres: names, slugs, aliases, external IDs, affiliations,
and the athlete.updated.v1 events they record."""

from datetime import date
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from abtal.modules.athletes import repository as repo
from abtal.modules.athletes import service as athletes
from abtal.modules.athletes.domain import (
    AliasKind,
    Athlete,
    AthleteChanges,
    AthleteGender,
    AthleteMergedError,
    AthleteNames,
    AthleteNotFoundError,
    AthleteStatus,
    ExternalIdTakenError,
    InvalidAthleteError,
    NameLang,
    NewAthlete,
    OrganizationNotFoundError,
    OrganizationType,
    OverlappingAffiliationError,
)
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.ids import new_id
from abtal.platform.outbox import envelope_from_row, outbox
from abtal.platform.unit_of_work import unit_of_work
from tests.contract.events.contracts import assert_matches_contract

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

CURATOR = Actor(type="user", id="kc-curator-1", role="curator")
MARIAM = NewAthlete(
    AthleteNames("مريم", "عادل", "Mariam", "Adel"),
    AthleteGender.WOMEN,
    date(2003, 5, 2),
    "alexandria",
)


async def register(db: Database, new: NewAthlete = MARIAM) -> Athlete:
    async with unit_of_work(db) as uow:
        return await athletes.register_athlete(uow, new, CURATOR)


async def events(db: Database) -> list[dict[str, Any]]:
    async with db.engine.connect() as connection:
        rows = (await connection.execute(select(outbox).order_by(outbox.c.id))).mappings().all()
    envelopes = [envelope_from_row(row) for row in rows]
    for envelope in envelopes:
        assert_matches_contract(envelope)
    return [envelope.payload for envelope in envelopes]


# ---------------------------------------------------------------- registering


async def test_registering_an_athlete_gives_a_slug_aliases_and_an_event(db: Database) -> None:
    athlete = await register(db)

    async with unit_of_work(db) as uow:
        aliases = await repo.aliases(uow.session, athlete.id)
        found = await athletes.get_athlete_by_slug(uow, "mariam-adel")
    assert found == athlete
    assert athlete.status is AthleteStatus.ACTIVE
    assert {(a["name"], a["lang"], a["normalized"]) for a in aliases} == {
        ("مريم عادل", "ar", "مريم عادل"),
        ("Mariam Adel", "en", "mariam adel"),
    }
    [event] = await events(db)
    assert event == {
        "athlete_id": str(athlete.id),
        "changed_fields": ["name_ar", "name_en", "gender", "birth_date", "governorate", "aliases"],
    }


async def test_slugs_stay_unique(db: Database) -> None:
    first, second, third = [await register(db) for _ in range(3)]

    assert [first.slug, second.slug, third.slug] == [
        "mariam-adel",
        "mariam-adel-2",
        "mariam-adel-3",
    ]


async def test_an_arabic_only_athlete_gets_an_id_slug(db: Database) -> None:
    athlete = await register(db, NewAthlete(AthleteNames("نور", "الشربيني"), AthleteGender.WOMEN))

    assert athlete.slug == f"athlete-{athlete.id.hex[-8:]}"


@pytest.mark.parametrize(
    ("new", "field"),
    [
        (NewAthlete(AthleteNames(given_en="Mariam"), AthleteGender.WOMEN), "names"),
        (NewAthlete(AthleteNames(given_en="  ", family_en="Adel"), AthleteGender.WOMEN), "names"),
        (NewAthlete(MARIAM.names, AthleteGender.WOMEN, date(2999, 1, 1)), "birth_date"),
        (NewAthlete(MARIAM.names, AthleteGender.WOMEN, governorate="Alex"), "governorate"),
    ],
)
async def test_invalid_athletes_are_refused_with_the_field(
    db: Database, new: NewAthlete, field: str
) -> None:
    with pytest.raises(InvalidAthleteError) as refused:
        await register(db, new)

    assert refused.value.field == field
    assert await events(db) == []


async def test_the_database_refuses_a_merged_athlete_without_a_survivor(db: Database) -> None:
    broken = Athlete(
        new_id(),
        "ghost",
        MARIAM.names,
        AthleteGender.WOMEN,
        None,
        None,
        None,
        AthleteStatus.MERGED,
        None,
    )

    with pytest.raises(IntegrityError, match="ck_athlete_merged_has_survivor"):
        async with unit_of_work(db) as uow:
            await repo.insert_athlete(uow.session, broken)


# ---------------------------------------------------------------- updating


async def test_renaming_keeps_the_old_name_as_an_alias(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        renamed = await athletes.update_athlete(
            uow,
            athlete.id,
            AthleteChanges(names=AthleteNames("مريم", "عادل", "Mariam", "Adel Ibrahim")),
            CURATOR,
        )
        aliases = {a["normalized"] for a in await repo.aliases(uow.session, athlete.id)}

    assert renamed.names.full_en == "Mariam Adel Ibrahim"
    assert renamed.slug == "mariam-adel"  # links stay stable
    assert aliases == {"مريم عادل", "mariam adel", "mariam adel ibrahim"}
    assert (await events(db))[-1]["changed_fields"] == ["name_en", "aliases"]


async def test_an_update_that_changes_nothing_records_no_event(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        await athletes.update_athlete(
            uow, athlete.id, AthleteChanges(governorate="alexandria"), CURATOR
        )

    assert len(await events(db)) == 1


async def test_clearing_a_field_and_changing_the_photo(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        updated = await athletes.update_athlete(
            uow,
            athlete.id,
            AthleteChanges(birth_date=None, photo_key="athletes/mariam.jpg"),
            CURATOR,
        )

    assert (updated.birth_date, updated.photo_key) == (None, "athletes/mariam.jpg")
    assert (await events(db))[-1]["changed_fields"] == ["birth_date", "photo"]


async def test_an_arabic_rename_and_the_edges_of_lookups(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        new_names = AthleteNames("مريم", "عادل إبراهيم", "Mariam", "Adel")
        await athletes.update_athlete(uow, athlete.id, AthleteChanges(names=new_names), CURATOR)
        blank_alias = await athletes.add_alias(
            uow, athlete.id, " ـ ", lang=NameLang.AR, kind=AliasKind.SOURCE, actor=CURATOR
        )
        blank_search = await athletes.similar_athletes(uow, "...")

    assert (await events(db))[-1]["changed_fields"] == ["name_ar", "aliases"]
    assert (blank_alias, blank_search) == (False, [])
    with pytest.raises(AthleteNotFoundError):
        async with unit_of_work(db) as uow:
            await athletes.get_athlete_by_slug(uow, "nobody")
    with pytest.raises(AthleteNotFoundError):
        async with unit_of_work(db) as uow:
            await athletes.update_athlete(uow, new_id(), AthleteChanges(), CURATOR)


async def test_merged_and_missing_athletes_cannot_be_changed(db: Database) -> None:
    survivor = await register(db)
    merged = Athlete(
        new_id(),
        "old-mariam",
        MARIAM.names,
        AthleteGender.WOMEN,
        None,
        None,
        None,
        AthleteStatus.MERGED,
        survivor.id,
    )
    async with unit_of_work(db) as uow:
        await repo.insert_athlete(uow.session, merged)

    with pytest.raises(AthleteMergedError, match=str(survivor.id)):
        async with unit_of_work(db) as uow:
            await athletes.update_athlete(
                uow, merged.id, AthleteChanges(governorate="cairo"), CURATOR
            )
    with pytest.raises(AthleteNotFoundError):
        async with unit_of_work(db) as uow:
            await athletes.get_athlete(uow, new_id())


# ---------------------------------------------------------------- names and matching


async def test_an_alias_is_added_once_whatever_its_spelling(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        first = await athletes.add_alias(
            uow,
            athlete.id,
            "Mariam Adil",
            lang=NameLang.EN,
            kind=AliasKind.TRANSLITERATION,
            actor=CURATOR,
        )
        again = await athletes.add_alias(
            uow, athlete.id, "MARIAM  ADIL", lang=NameLang.EN, kind=AliasKind.SOURCE, actor=CURATOR
        )

    assert (first, again) == (True, False)
    assert len(await events(db)) == 2  # registration, then one alias


async def test_similar_names_find_the_athlete_in_either_script(db: Database) -> None:
    mariam = await register(db)
    salah = await register(
        db, NewAthlete(AthleteNames("محمد", "صلاح", "Mohamed", "Salah"), AthleteGender.MEN)
    )
    async with unit_of_work(db) as uow:
        latin = await athletes.similar_athletes(uow, "Mariam Adil")
        arabic = await athletes.similar_athletes(uow, "مريم عادِل")  # with a kasra
        none = await athletes.similar_athletes(uow, "Zzz Qqq")

    assert latin[0].athlete_id == mariam.id
    assert salah.id not in {match.athlete_id for match in latin}
    assert (arabic[0].athlete_id, arabic[0].score) == (mariam.id, 1.0)
    assert none == []


async def test_external_ids_belong_to_one_athlete(db: Database) -> None:
    mariam = await register(db)
    nour = await register(
        db, NewAthlete(AthleteNames(given_en="Nour", family_en="Samy"), AthleteGender.WOMEN)
    )
    async with unit_of_work(db) as uow:
        await athletes.link_external_id(uow, mariam.id, "uipm", "EGY-0042")
        await athletes.link_external_id(uow, mariam.id, "uipm", "EGY-0042")  # again: fine

    with pytest.raises(ExternalIdTakenError) as taken:
        async with unit_of_work(db) as uow:
            await athletes.link_external_id(uow, nour.id, "uipm", "EGY-0042")
    async with unit_of_work(db) as uow:
        owner = await athletes.athlete_by_external_id(uow, "uipm", "EGY-0042")
        nobody = await athletes.athlete_by_external_id(uow, "uipm", "EGY-9999")

    assert taken.value.owner == mariam.id
    assert (owner, nobody) == (mariam.id, None)


# ---------------------------------------------------------------- affiliations


async def test_affiliations_may_follow_each_other_but_never_overlap(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        smouha = await athletes.register_organization(
            uow, OrganizationType.CLUB, "سموحة", "Smouha SC"
        )
        ahly = await athletes.register_organization(uow, OrganizationType.CLUB, "الأهلي", "Al Ahly")
        team = await athletes.register_organization(
            uow, OrganizationType.NATIONAL_TEAM, "منتخب مصر", "Egypt"
        )
        await athletes.add_affiliation(
            uow,
            athlete.id,
            organization_id=smouha.id,
            sport_key="pentathlon",
            valid_from=date(2019, 1, 1),
            valid_to=date(2021, 9, 1),
            actor=CURATOR,
        )
        await athletes.add_affiliation(
            uow,
            athlete.id,
            organization_id=ahly.id,
            sport_key="pentathlon",
            valid_from=date(2021, 9, 1),
            valid_to=None,
            actor=CURATOR,
        )
        await athletes.add_affiliation(
            uow,
            athlete.id,
            organization_id=team.id,
            sport_key="pentathlon",
            valid_from=date(2022, 1, 1),
            valid_to=None,
            actor=CURATOR,
        )
        await athletes.add_affiliation(
            uow,
            athlete.id,
            organization_id=smouha.id,
            sport_key="swimming",
            valid_from=date(2020, 1, 1),
            valid_to=None,
            actor=CURATOR,
        )

    with pytest.raises(OverlappingAffiliationError, match="club for pentathlon"):
        async with unit_of_work(db) as uow:
            await athletes.add_affiliation(
                uow,
                athlete.id,
                organization_id=smouha.id,
                sport_key="pentathlon",
                valid_from=date(2023, 1, 1),
                valid_to=None,
                actor=CURATOR,
            )
    async with unit_of_work(db) as uow:
        kept = await athletes.affiliations(uow, athlete.id)

    assert [(a.organization_type, a.sport_key, a.valid_from) for a in kept] == [
        (OrganizationType.CLUB, "pentathlon", date(2019, 1, 1)),
        (OrganizationType.CLUB, "swimming", date(2020, 1, 1)),
        (OrganizationType.CLUB, "pentathlon", date(2021, 9, 1)),
        (OrganizationType.NATIONAL_TEAM, "pentathlon", date(2022, 1, 1)),
    ]
    assert [event["changed_fields"] for event in await events(db)][1:] == [["affiliations"]] * 4


async def test_affiliation_rules(db: Database) -> None:
    athlete = await register(db)
    async with unit_of_work(db) as uow:
        club = await athletes.register_organization(
            uow, OrganizationType.CLUB, "سموحة", "Smouha SC"
        )

    with pytest.raises(InvalidAthleteError, match="valid_to"):
        async with unit_of_work(db) as uow:
            await athletes.add_affiliation(
                uow,
                athlete.id,
                organization_id=club.id,
                sport_key="squash",
                valid_from=date(2024, 1, 1),
                valid_to=date(2023, 1, 1),
                actor=CURATOR,
            )
    with pytest.raises(OrganizationNotFoundError):
        async with unit_of_work(db) as uow:
            await athletes.add_affiliation(
                uow,
                athlete.id,
                organization_id=new_id(),
                sport_key="squash",
                valid_from=date(2024, 1, 1),
                valid_to=None,
                actor=CURATOR,
            )
    with pytest.raises(InvalidAthleteError, match="country"):
        async with unit_of_work(db) as uow:
            await athletes.register_organization(
                uow, OrganizationType.CLUB, "نادي", "Club", country="eg"
            )
