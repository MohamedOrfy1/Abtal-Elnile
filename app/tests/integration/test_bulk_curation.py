"""Bulk curation (build step 15d) against real Postgres: "create athletes from source IDs" and
"approve all", which must keep every rule that matching and approving one row keeps."""

from datetime import date
from uuid import UUID

import pytest

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as curation_repo
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import MatchStatus, NotAllowedError, ReviewStatus, StagedFilter
from abtal.platform.auth import Principal
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.integration.test_curation import (
    BAD,
    CURATOR,
    EDITOR,
    NOUR,
    OTHER_EDITOR,
    SOURCE,
    events,
    imported,
)

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

NOBODY = Principal("kc-fan", "fan", frozenset())


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def catalog(db: Database, plugins: PluginRegistry) -> None:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)


@pytest.fixture
async def nour(db: Database, catalog: None) -> UUID:
    """Nour Samy, already on the platform (the same athlete as in test_curation)."""
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Nour", family_en="Samy"),
        athletes.AthleteGender.WOMEN,
        date(2001, 3, 4),
    )
    async with unit_of_work(db) as uow:
        return (await athletes.register_athlete(uow, new, Actor.system("test"))).id


def row(
    ref: str, name: str, external_id: str, *, category: str = "senior_men", day: int = 1
) -> str:
    return (
        f"{ref},{SOURCE},Open {day},world,2026-10-{day:02d},singles,{category},1,"
        f"{name},,{external_id},W,"
    )


async def by_ref(db: Database) -> dict[str, curation.StagedResult]:
    async with unit_of_work(db) as uow:
        found = await curation.list_staged(uow, StagedFilter(), CURATOR, limit=100)
    return {s.external_key.rsplit(":", 1)[1]: s for s in found}


# ---------------------------------------------------------------- create athletes from source IDs


async def test_each_source_athlete_gets_one_athlete_and_all_their_rows(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(
        db,
        plugins,
        row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal", day=1),
        row("a2", "Mostafa Asal", "enwiki:Mostafa_Asal", day=2),
        row("a3", "M. Asal", "enwiki:Mostafa_Asal", day=3),
        row("f1", "Ali Farag", "enwiki:Ali_Farag"),
        row("x1", "Youssef Ibrahim", ""),  # no source ID: a person decides
    )

    outcome = await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)

    rows = await by_ref(db)
    assert (outcome.athletes_created, outcome.athletes_linked, outcome.rows_matched) == (2, 0, 4)
    assert outcome.skipped == ()
    asal = rows["a1"].athlete_id
    assert asal is not None
    assert rows["a1"].match_status is MatchStatus.NEW
    assert {rows[r].athlete_id for r in ("a2", "a3")} == {asal}
    assert rows["f1"].athlete_id not in {None, asal}
    assert rows["x1"].athlete_id is None
    async with unit_of_work(db) as uow:
        created = await athletes.get_athlete(uow, asal)
        assert await athletes.athlete_by_external_id(uow, "enwiki", "Mostafa_Asal") == asal
        [entry] = await curation_repo.audit_entries(uow.session, "staged_result", rows["a1"].id)
    assert (created.names.given_en, created.names.family_en) == ("Mostafa", "Asal")
    assert created.gender is athletes.AthleteGender.MEN
    assert entry["actor"]["id"] == CURATOR.subject


async def test_a_source_athlete_is_left_for_a_person_when_creating_could_be_wrong(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    await imported(
        db,
        plugins,
        row("s1", "Salah", "enwiki:Salah"),  # one word
        row("g1", "Sam Lee", "enwiki:Sam_Lee", category="senior_men"),
        row("g2", "Sam Lee", "enwiki:Sam_Lee", category="senior_women", day=2),  # two genders
        row("n1", "Nour Samy", "enwiki:Nour_Samy", category="senior_women"),  # like an athlete
    )

    outcome = await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)

    rows = await by_ref(db)
    assert (outcome.athletes_created, outcome.rows_matched) == (0, 0)
    reasons = dict(outcome.skipped)
    assert set(reasons) == {"enwiki:Salah", "enwiki:Sam_Lee", "enwiki:Nour_Samy"}
    assert "one word" in reasons["enwiki:Salah"]
    assert "gender" in reasons["enwiki:Sam_Lee"]
    assert "already on the platform" in reasons["enwiki:Nour_Samy"]
    assert all(r.athlete_id is None for r in rows.values())


async def test_a_source_id_already_linked_matches_its_athlete(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    await imported(db, plugins, row("n1", "N. Samy", "enwiki:Nour_Samy", category="senior_women"))
    async with unit_of_work(db) as uow:
        await athletes.link_external_id(uow, nour, "enwiki", "Nour_Samy")

    outcome = await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)

    rows = await by_ref(db)
    assert (outcome.athletes_created, outcome.athletes_linked, outcome.rows_matched) == (0, 1, 1)
    assert (rows["n1"].match_status, rows["n1"].athlete_id) == (MatchStatus.CONFIRMED, nour)


async def test_creating_athletes_twice_creates_nothing_more(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(db, plugins, row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal"))
    await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)

    again = await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)

    assert again == curation.BulkMatchOutcome()


async def test_only_one_source_athlete_when_the_filter_names_it(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(
        db,
        plugins,
        row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal"),
        row("f1", "Ali Farag", "enwiki:Ali_Farag"),
    )

    only = StagedFilter(athlete_external_id="enwiki:Ali_Farag")
    outcome = await curation.create_athletes_from_source_ids(db, plugins, only, CURATOR)

    rows = await by_ref(db)
    assert outcome.athletes_created == 1
    assert rows["f1"].athlete_id is not None
    assert rows["a1"].athlete_id is None


async def test_source_groups_count_each_source_athletes_rows(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(
        db,
        plugins,
        row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal", day=1),
        row("a2", "Mostafa Asal", "enwiki:Mostafa_Asal", day=2),
        row("f1", "Ali Farag", "enwiki:Ali_Farag"),
    )
    async with unit_of_work(db) as uow:
        groups = await curation.source_groups(uow, StagedFilter(), CURATOR)

    assert [(g.external_id, g.rows, g.unmatched, g.athlete_id) for g in groups] == [
        ("enwiki:Mostafa_Asal", 2, 2, None),
        ("enwiki:Ali_Farag", 1, 1, None),
    ]


async def test_creating_athletes_needs_the_curator_role(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    with pytest.raises(NotAllowedError):
        await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), NOBODY)


# ---------------------------------------------------------------- create athletes from names


async def name_groups(db: Database, plugins: PluginRegistry) -> dict[str, curation.NameGroup]:
    found = await curation.name_groups(db, plugins, StagedFilter(), CURATOR)
    return {g.name_en or "": g for g in found}


async def test_rows_without_a_source_id_are_grouped_by_the_name_as_written(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(
        db,
        plugins,
        row("y1", "Youssef Ibrahim", "", day=1),
        row("y2", "Youssef Ibrahim", "", day=9),
        row("h1", "Hana Ismail", "", category="senior_women"),
        row("s1", "Salah", ""),  # one word: left for a person
        row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal"),  # has a source ID: not offered here
    )

    groups = await name_groups(db, plugins)

    assert set(groups) == {"Youssef Ibrahim", "Hana Ismail", "Salah"}
    youssef = groups["Youssef Ibrahim"]
    assert (youssef.rows, youssef.competitions, youssef.gender, youssef.blocked) == (
        2,
        2,
        "m",
        None,
    )
    assert (youssef.first_date, youssef.last_date) == (date(2026, 10, 1), date(2026, 10, 9))
    assert groups["Hana Ismail"].gender == "f"
    assert "one word" in (groups["Salah"].blocked or "")
    assert next(iter(groups)) == "Youssef Ibrahim"  # the largest group first


async def test_a_chosen_name_gets_one_athlete_and_all_its_rows(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(
        db,
        plugins,
        row("y1", "Youssef Ibrahim", "", day=1),
        row("y2", "Youssef Ibrahim", "", day=2),
        row("h1", "Hana Ismail", "", category="senior_women"),
    )
    youssef = (await name_groups(db, plugins))["Youssef Ibrahim"]

    outcome = await curation.create_athletes_from_names(
        db, plugins, StagedFilter(), [youssef.key], CURATOR
    )

    rows = await by_ref(db)
    assert (outcome.athletes_created, outcome.rows_matched, outcome.skipped) == (1, 2, ())
    athlete_id = rows["y1"].athlete_id
    assert athlete_id is not None
    assert rows["y2"].athlete_id == athlete_id
    assert (rows["y1"].match_status, rows["y2"].match_status) == (
        MatchStatus.NEW,
        MatchStatus.CONFIRMED,
    )
    assert rows["h1"].athlete_id is None  # not chosen: still waiting
    async with unit_of_work(db) as uow:
        created = await athletes.get_athlete(uow, athlete_id)
        [first] = await curation_repo.audit_entries(uow.session, "staged_result", rows["y1"].id)
        [second] = await curation_repo.audit_entries(uow.session, "staged_result", rows["y2"].id)
    assert (created.names.given_en, created.names.family_en) == ("Youssef", "Ibrahim")
    assert created.gender is athletes.AthleteGender.MEN
    assert (first["action"], second["action"]) == (
        "staged_result.matched",
        "staged_result.matched_by_name",
    )
    assert first["actor"]["id"] == second["actor"]["id"] == CURATOR.subject


async def test_a_name_that_now_looks_like_an_athlete_is_left_for_a_person(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(db, plugins, row("n1", "Nour Samy", "", category="senior_women"))
    key = (await name_groups(db, plugins))["Nour Samy"].key
    # Someone registers her after the row was staged, so the row itself still says unmatched.
    new = athletes.NewAthlete(
        athletes.AthleteNames(given_en="Nour", family_en="Samy"), athletes.AthleteGender.WOMEN
    )
    async with unit_of_work(db) as uow:
        await athletes.register_athlete(uow, new, Actor.system("test"))

    groups = await name_groups(db, plugins)
    outcome = await curation.create_athletes_from_names(db, plugins, StagedFilter(), [key], CURATOR)

    assert "already on the platform" in (groups["Nour Samy"].blocked or "")
    assert outcome.athletes_created == 0
    [(name, reason)] = outcome.skipped
    assert (name, "already on the platform" in reason) == ("Nour Samy", True)
    assert (await by_ref(db))["n1"].athlete_id is None


async def test_choosing_a_name_twice_creates_one_athlete(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    await imported(db, plugins, row("y1", "Youssef Ibrahim", ""))
    key = (await name_groups(db, plugins))["Youssef Ibrahim"].key

    first = await curation.create_athletes_from_names(
        db, plugins, StagedFilter(), [key, key], CURATOR
    )
    again = await curation.create_athletes_from_names(db, plugins, StagedFilter(), [key], CURATOR)

    assert first.athletes_created == 1
    assert again.athletes_created == 0
    assert again.skipped == ((key, "no results wait under this name any more"),)
    assert await name_groups(db, plugins) == {}


async def test_creating_athletes_from_names_needs_the_curator_role(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    with pytest.raises(NotAllowedError):
        await curation.name_groups(db, plugins, StagedFilter(), NOBODY)
    with pytest.raises(NotAllowedError):
        await curation.create_athletes_from_names(db, plugins, StagedFilter(), ["x"], NOBODY)


# ---------------------------------------------------------------- approve all


async def test_approve_all_verifies_and_publishes_what_one_by_one_would(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    [ready] = await imported(db, plugins, NOUR)  # matched to Nour by name and birth date below
    [problem] = await imported(db, plugins, BAD)
    [mine] = await imported(db, plugins, NOUR.replace("r1,", "m1,"), by=EDITOR)
    [unmatched] = await imported(db, plugins, row("x1", "Youssef Ibrahim", ""))
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, ready.id, nour, CURATOR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, mine.id, nour, EDITOR)

    outcome = await curation.approve_all(db, plugins, StagedFilter(), EDITOR)

    assert (outcome.verified, outcome.published, outcome.failed, outcome.remaining) == (
        1,
        1,
        (),
        0,
    )
    assert dict(outcome.skipped) == {"entered_by_you": 1, "has_problems": 1, "no_athlete": 1}
    async with unit_of_work(db) as uow:
        after = {
            s.id: s for s in await curation.list_staged(uow, StagedFilter(), CURATOR, limit=100)
        }
        audit = await curation_repo.audit_entries(uow.session, "staged_result", ready.id)
    assert after[ready.id].review_status is ReviewStatus.PUBLISHED
    assert after[ready.id].verified_by == EDITOR.subject
    for left in (problem, mine, unmatched):
        assert after[left.id].review_status is ReviewStatus.PENDING
    assert [e["action"] for e in audit][-2:] == [
        "staged_result.verified_in_bulk",
        "staged_result.published",
    ]
    assert [e.event_type for e in await events(db)].count("result.published.v1") == 1


async def test_approve_all_publishes_rows_another_editor_verified(
    db: Database, plugins: PluginRegistry, catalog: None, nour: UUID
) -> None:
    [staged] = await imported(db, plugins, NOUR, by=EDITOR)
    async with unit_of_work(db) as uow:
        await curation.confirm_athlete(uow, staged.id, nour, CURATOR)
    async with unit_of_work(db) as uow:
        await curation.verify(uow, staged.id, OTHER_EDITOR)

    outcome = await curation.approve_all(db, plugins, StagedFilter(), EDITOR)

    assert (outcome.verified, outcome.published) == (0, 1)


async def test_approve_all_works_through_a_large_queue_in_turns(
    db: Database, plugins: PluginRegistry, catalog: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    await imported(
        db,
        plugins,
        row("a1", "Mostafa Asal", "enwiki:Mostafa_Asal", day=1),
        row("a2", "Mostafa Asal", "enwiki:Mostafa_Asal", day=2),
        row("a3", "Mostafa Asal", "enwiki:Mostafa_Asal", day=3),
    )
    await curation.create_athletes_from_source_ids(db, plugins, StagedFilter(), CURATOR)
    monkeypatch.setattr(curation, "MAX_APPROVAL", 2)

    first = await curation.approve_all(db, plugins, StagedFilter(), EDITOR)
    second = await curation.approve_all(db, plugins, StagedFilter(), EDITOR)

    assert (first.published, first.remaining) == (2, 1)
    assert (second.published, second.remaining) == (1, 0)


async def test_approve_all_needs_the_editor_role(
    db: Database, plugins: PluginRegistry, catalog: None
) -> None:
    with pytest.raises(NotAllowedError):
        await curation.approve_all(db, plugins, StagedFilter(), CURATOR)
