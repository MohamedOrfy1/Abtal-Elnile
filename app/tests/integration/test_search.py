"""Athlete search against real Meilisearch and Postgres (ADR-006): names in either language and
any common spelling find the athlete; the index follows events; the public API answers."""

from collections.abc import AsyncIterator
from datetime import date
from typing import Any
from uuid import UUID

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from abtal.app import create_app
from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.search import service as search
from abtal.modules.search.api.consumers import SearchConsumer
from abtal.modules.search.domain import ATHLETES_INDEX
from abtal.platform.db import Database
from abtal.platform.events import Actor, new_event
from abtal.platform.sessions import MemorySessionStore
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.integration.conftest import MEILI_KEY
from tests.tokens import TestIssuer

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EDITOR = Actor(type="user", id="kc-editor", role="editor")


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def meili(meili_url: str) -> AsyncIterator[search.MeiliClient]:
    client = search.MeiliClient.connect(meili_url, MEILI_KEY)
    await search.ensure_ready(client)
    await client.delete_all(ATHLETES_INDEX)
    try:
        yield client
    finally:
        await client.close()


async def _athlete(
    db: Database,
    *,
    ar: tuple[str, str] | None,
    en: tuple[str, str] | None,
    gender: athletes.AthleteGender = athletes.AthleteGender.WOMEN,
    aliases: tuple[str, ...] = (),
) -> athletes.Athlete:
    names = athletes.AthleteNames(
        ar[0] if ar else None, ar[1] if ar else None, en[0] if en else None, en[1] if en else None
    )
    async with unit_of_work(db) as uow:
        found = await athletes.register_athlete(
            uow, athletes.NewAthlete(names, gender, date(1996, 1, 1)), EDITOR
        )
        for alias in aliases:
            await athletes.add_alias(
                uow,
                found.id,
                alias,
                lang=athletes.NameLang.EN,
                kind=athletes.AliasKind.SPELLING,
                actor=EDITOR,
            )
    return found


async def _squash_result(db: Database, plugins: PluginRegistry, athlete_id: UUID) -> None:
    on = date(2026, 3, 1)
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
        meet = await competitions.find_or_create_competition(
            uow,
            competitions.NewCompetition(
                "squash", "Open", competitions.CompetitionLevel.WORLD, on, on
            ),
            EDITOR,
        )
        event = await competitions.find_or_create_event(
            uow,
            meet.id,
            competitions.NewEvent("singles", "senior_women", competitions.Round.DRAW, on),
            EDITOR,
        )
        await competitions.publish_result(
            uow,
            plugins,
            competitions.NewResult(
                event.id, athlete_id, 1, {"placement_round": "W"}, 2, "https://example.org/r"
            ),
            EDITOR,
        )


async def _index(db: Database, meili: search.MeiliClient, *ids: UUID) -> None:
    async with unit_of_work(db) as uow:
        for athlete_id in ids:
            await search.index_athlete(uow, meili, athlete_id)


async def _slugs(meili: search.MeiliClient, query: str, **filters: Any) -> list[str]:
    hits, _total = await search.search_athletes(meili, query, **filters)
    return [hit.slug for hit in hits]


@pytest.fixture
async def people(
    db: Database, plugins: PluginRegistry, meili: search.MeiliClient
) -> dict[str, athletes.Athlete]:
    found = {
        "nour": await _athlete(db, ar=("نور", "الشربيني"), en=("Nour", "El Sherbini")),
        "mohammed": await _athlete(
            db, ar=None, en=("Mohammed", "Elshorbagy"), gender=athletes.AthleteGender.MEN
        ),
        "mostafa": await _athlete(
            db,
            ar=("مصطفى", "عسل"),
            en=None,
            gender=athletes.AthleteGender.MEN,
            aliases=("Moustafa Assal",),
        ),
        "hania": await _athlete(db, ar=("هانيا", "الحمامي"), en=("Hania", "El Hammamy")),
    }
    await _squash_result(db, plugins, found["nour"].id)
    await _index(db, meili, *(a.id for a in found.values()))
    return found


# ---------------------------------------------------------------- finding people


@pytest.mark.parametrize(
    ("query", "who"),
    [
        ("Nour El Sherbini", "nour"),
        ("nour elsherbini", "nour"),  # the article joined
        ("Sherbini", "nour"),  # the article dropped
        ("Sherbiny", "nour"),  # a typo
        ("نور الشربيني", "nour"),
        ("شربيني", "nour"),  # the Arabic article dropped
        ("نُور", "nour"),  # tashkeel
        ("Mohamed", "mohammed"),  # another spelling
        ("محمد", "mohammed"),  # Arabic finds an athlete known only in English
        ("مصطفي عسل", "mostafa"),  # ى typed as ي
        ("Mostafa", "mostafa"),  # English finds an athlete known only in Arabic
        ("Assal", "mostafa"),  # an alias
    ],
)
async def test_names_in_either_language_and_any_common_spelling(
    meili: search.MeiliClient, people: dict[str, athletes.Athlete], query: str, who: str
) -> None:
    found = await _slugs(meili, query)

    assert found, f"{query!r} found nobody"
    assert found[0] == people[who].slug


async def test_filters_narrow_the_search(
    meili: search.MeiliClient, people: dict[str, athletes.Athlete]
) -> None:
    assert await _slugs(meili, "", sport="squash") == [people["nour"].slug]
    men = await _slugs(meili, "", gender="m")
    assert sorted(men) == sorted([people["mohammed"].slug, people["mostafa"].slug])
    assert await _slugs(meili, "Hania", gender="m") == []


async def test_age_groups_come_from_the_categories_an_athlete_competed_in(
    meili: search.MeiliClient, people: dict[str, athletes.Athlete]
) -> None:
    assert await _slugs(meili, "", age_group="senior") == [people["nour"].slug]
    assert await _slugs(meili, "", age_group="u19") == []
    assert await _slugs(meili, "", age_group='senior" OR gender = "m') == []  # quoted, not code


# ---------------------------------------------------------------- keeping the index current


async def test_the_consumer_reindexes_the_athletes_an_event_names(
    db: Database, meili: search.MeiliClient, people: dict[str, athletes.Athlete]
) -> None:
    hania = people["hania"]
    async with unit_of_work(db) as uow:
        await athletes.add_alias(
            uow,
            hania.id,
            "Hanya Hamami",
            lang=athletes.NameLang.EN,
            kind=athletes.AliasKind.SPELLING,
            actor=EDITOR,
        )
    assert people["hania"].slug not in await _slugs(meili, "Hamami Hanya")

    event = new_event(
        "athlete.updated.v1", {"athlete_id": str(hania.id), "changed_fields": ["aliases"]}, EDITOR
    )
    async with unit_of_work(db) as uow:
        await SearchConsumer(meili).handle(event, uow)

    assert (await _slugs(meili, "Hamami Hanya"))[0] == hania.slug


async def test_a_merged_athlete_leaves_the_index(
    db: Database, meili: search.MeiliClient, people: dict[str, athletes.Athlete]
) -> None:
    hania, nour = people["hania"], people["nour"]
    async with db.engine.begin() as connection:
        await connection.execute(
            text("UPDATE athlete SET status = 'merged', merged_into_id = :into WHERE id = :id"),
            {"into": nour.id, "id": hania.id},
        )

    await _index(db, meili, hania.id)

    assert hania.slug not in await _slugs(meili, "Hania El Hammamy")


async def test_reindexing_rebuilds_everything_from_postgres(
    db: Database, meili: search.MeiliClient, people: dict[str, athletes.Athlete]
) -> None:
    await meili.delete_all(ATHLETES_INDEX)
    assert await _slugs(meili, "Nour") == []

    async with unit_of_work(db) as uow:
        count = await search.reindex_all(uow, meili)

    assert count == len(people)
    assert (await _slugs(meili, "Nour"))[0] == people["nour"].slug


# ---------------------------------------------------------------- over HTTP


@pytest.fixture
async def client(
    db: Database,
    postgres_url: str,
    meili_url: str,
    plugins: PluginRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[TestClient]:
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    app = create_app(
        Settings(),
        plugins=plugins,
        token_verifier=TestIssuer().verifier(),
        session_store=MemorySessionStore(),
        meili=search.MeiliClient.connect(meili_url, MEILI_KEY),
    )
    with TestClient(app) as http:
        yield http


async def test_public_search_over_http(
    client: TestClient, people: dict[str, athletes.Athlete]
) -> None:
    response = client.get("/v1/athletes", params={"q": "شربيني", "lang": "ar"})

    assert response.status_code == 200, response.text
    body = response.json()
    [first, *_] = body["items"]
    assert (first["slug"], first["display_name"]) == (people["nour"].slug, "نور الشربيني")
    assert first["sports"] == ["squash"]
    assert response.headers["cache-control"].startswith("public, max-age=60")
    assert "birth" not in response.text


async def test_public_search_pages(client: TestClient, people: dict[str, athletes.Athlete]) -> None:
    first = client.get("/v1/athletes", params={"limit": 3}).json()
    assert len(first["items"]) == 3
    assert first["estimated_total"] == len(people)
    rest = client.get("/v1/athletes", params={"limit": 3, "cursor": first["next_cursor"]}).json()
    assert len(rest["items"]) == 1
    assert rest["next_cursor"] is None
    seen = {a["slug"] for a in first["items"] + rest["items"]}
    assert seen == {a.slug for a in people.values()}


async def test_search_down_is_a_503_problem(
    db: Database, postgres_url: str, plugins: PluginRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    down = search.MeiliClient(
        httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _r: httpx2.Response(503)))
    )
    app = create_app(
        Settings(),
        plugins=plugins,
        token_verifier=TestIssuer().verifier(),
        session_store=MemorySessionStore(),
        meili=down,
    )
    with TestClient(app) as http:
        response = http.get("/v1/athletes", params={"q": "Nour"})

    assert response.status_code == 503
    assert response.json()["type"].endswith("/search-unavailable")
    assert response.json()["trace_id"]
