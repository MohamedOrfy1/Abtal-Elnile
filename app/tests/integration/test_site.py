"""The public site against real Postgres and Meilisearch: every page in both languages, built
from the same service calls as the API, cacheable, private where it must be."""

from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from abtal.app import create_app
from abtal.modules.search import service as search
from abtal.modules.search.domain import ATHLETES_INDEX
from abtal.platform.db import Database
from abtal.platform.sessions import MemorySessionStore
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.integration.conftest import MEILI_KEY
from tests.integration.published import World, build_world
from tests.tokens import TestIssuer

pytestmark = [pytest.mark.integration, pytest.mark.anyio]


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def world(db: Database, plugins: PluginRegistry, meili_url: str) -> World:
    built = await build_world(db, plugins)
    meili = search.MeiliClient.connect(meili_url, MEILI_KEY)
    try:
        async with unit_of_work(db) as uow:
            await search.reindex_all(uow, meili)
    finally:
        await meili.close()
    return built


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
    with TestClient(app, follow_redirects=False) as http:
        yield http


def page(client: TestClient, path: str, **params: Any) -> str:
    response = client.get(path, params=params)
    assert response.status_code == 200, response.text[:500]
    assert response.headers["content-type"] == "text/html; charset=utf-8"
    return response.text


async def test_the_home_page_in_arabic_and_english(client: TestClient, world: World) -> None:
    arabic = page(client, "/")
    english = page(client, "/", lang="en")

    assert '<html lang="ar" dir="rtl">' in arabic
    assert "أبطالنا في كل ملاعب العالم" in arabic
    assert "بطولة الجمهورية" in arabic  # the latest competition, by its Arabic name
    assert '<html lang="en" dir="ltr">' in english
    assert "National Championships" in english
    assert 'href="/athletes?lang=en"' in english  # links keep the language


async def test_searching_athletes_and_the_htmx_partial(client: TestClient, world: World) -> None:
    full = page(client, "/athletes", q="فريدة")
    partial = client.get("/athletes", params={"q": "Farida"}, headers={"HX-Request": "true"})

    assert f'href="/athletes/{world.farida.slug}"' in full
    assert partial.text.lstrip().startswith('<div id="hits"')
    assert "<html" not in partial.text
    assert partial.headers["vary"] == "HX-Request"
    assert "لا يوجد بطل بهذا الاسم" in page(client, "/athletes", q="zzzzqqq")


async def test_search_down_says_so_and_the_rest_still_works(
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
        assert "البحث متوقف مؤقتًا" in page(http, "/athletes", q="Nour")
        assert "أبطالنا" in page(http, "/")  # the home page leaves the athlete count out


async def test_an_athletes_page(client: TestClient, world: World) -> None:
    html = page(client, f"/athletes/{world.farida.slug}")

    assert "فريدة كمال" in html
    assert "Farida Kamal" in html
    assert "مواليد 2000" in html
    assert "نادي سموحة" in html
    assert "#1" in html  # her national ranking
    assert "56.90s" in html  # her record, and the corrected result
    assert "57.10s" not in html  # the result the correction replaced


async def test_a_minors_page_shows_no_birth_year(client: TestClient, world: World) -> None:
    html = page(client, f"/athletes/{world.jana.slug}")

    assert "مواليد" not in html
    assert str(world.jana.birth_date.year) not in html  # type: ignore[union-attr]


async def test_an_athletes_results_and_a_missing_athlete(client: TestClient, world: World) -> None:
    assert "بطولة الجمهورية" in page(client, f"/athletes/{world.farida.slug}/results")

    missing = client.get("/athletes/nobody-at-all")
    assert missing.status_code == 404
    assert "هذه الصفحة غير موجودة" in missing.text


async def test_competitions_and_one_competition(client: TestClient, world: World) -> None:
    listed = page(client, "/competitions", sport="swimming", lang="en")
    detail = page(client, f"/competitions/{world.competition_id}", lang="en")

    assert f"/competitions/{world.competition_id}" in listed
    assert "Farida Kamal" in detail
    assert "Jana Adel" in detail
    assert "example.org" in detail  # the source line names where results came from


async def test_rankings_and_the_picker(client: TestClient, world: World) -> None:
    html = page(client, "/rankings/swimming/100_free_lcm/senior_women")
    assert "فريدة كمال" in html

    picked = client.get(
        "/rankings/swimming",
        params={"discipline": "100_free_lcm", "category": "senior_women", "lang": "en"},
    )
    assert picked.status_code == 303
    assert picked.headers["location"] == ("/rankings/swimming/100_free_lcm/senior_women?lang=en")
    assert client.get("/rankings/curling").status_code == 404
    assert client.get("/rankings").headers["location"].startswith("/rankings/")


async def test_records_with_their_history(client: TestClient, world: World) -> None:
    html = page(client, "/records/swimming", history="true")

    assert "فريدة كمال" in html
    assert "56.90s" in html
    assert client.get("/records").headers["location"] == "/records/swimming"


async def test_pages_are_cacheable_and_secured(client: TestClient, world: World) -> None:
    first = client.get(f"/athletes/{world.farida.slug}")
    assert first.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=300"
    assert "script-src 'self'" in first.headers["content-security-policy"]
    assert first.headers["x-frame-options"] == "DENY"

    again = client.get(
        f"/athletes/{world.farida.slug}", headers={"If-None-Match": first.headers["etag"]}
    )
    assert again.status_code == 304
    assert client.get("/static/site.css").status_code == 200
    assert "content-security-policy" not in client.get("/v1/sports").headers


async def test_a_merged_athlete_redirects(client: TestClient, db: Database, world: World) -> None:
    async with db.engine.begin() as connection:
        await connection.execute(
            text("UPDATE athlete SET status = 'merged', merged_into_id = :into WHERE id = :id"),
            {"into": world.farida.id, "id": world.jana.id},
        )

    response = client.get(f"/athletes/{world.jana.slug}", params={"lang": "en"})

    assert response.status_code == 301
    assert response.headers["location"] == f"/athletes/{world.farida.slug}?lang=en"


async def test_the_index_is_this_tests_own(world: World, meili_url: str) -> None:
    meili = search.MeiliClient.connect(meili_url, MEILI_KEY)
    try:
        hits, total = await meili.search(ATHLETES_INDEX, "", filters=[], limit=10, offset=0)
    finally:
        await meili.close()
    assert total == 2
    assert {h["slug"] for h in hits} == {world.farida.slug, world.jana.slug}
