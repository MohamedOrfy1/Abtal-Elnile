"""The public API over HTTP against real Postgres: what the public sees, in both languages, with
caching headers, the correction chain, and athletes' privacy."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from abtal.app import create_app
from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.rankings import service as rankings
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.http.problems import PROBLEM_JSON
from abtal.platform.sessions import MemorySessionStore
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.tokens import TestIssuer

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

EDITOR = Actor(type="user", id="kc-editor", role="editor")
THIS_SEASON = str(datetime.now(UTC).year)
TODAY = datetime.now(UTC).date()


@dataclass
class World:
    farida: athletes.Athlete  # an adult swimmer with a club, a ranking and a record
    jana: athletes.Athlete  # a minor
    old: competitions.Result  # Farida's first result, since corrected
    fixed: competitions.Result  # its correction
    retracted: competitions.Result
    event_id: UUID
    competition_id: UUID


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


async def _register(
    db: Database, given: tuple[str, str], family: tuple[str, str], born: date
) -> athletes.Athlete:
    new = athletes.NewAthlete(
        athletes.AthleteNames(given[0], family[0], given[1], family[1]),
        athletes.AthleteGender.WOMEN,
        born,
    )
    async with unit_of_work(db) as uow:
        return await athletes.register_athlete(uow, new, EDITOR)


async def _publish(  # noqa: PLR0917
    db: Database, plugins: PluginRegistry, athlete_id: UUID, time_ms: int, rank: int, on: date
) -> competitions.Result:
    async with unit_of_work(db) as uow:
        meet = await competitions.find_or_create_competition(
            uow,
            competitions.NewCompetition(
                "swimming",
                "National Championships",
                competitions.CompetitionLevel.NATIONAL,
                on,
                on,
                name_ar="بطولة الجمهورية",
                city="Cairo",
            ),
            EDITOR,
        )
        event = await competitions.find_or_create_event(
            uow,
            meet.id,
            competitions.NewEvent("100_free_lcm", "senior_women", competitions.Round.FINAL, on),
            EDITOR,
        )
        payload = {"status": "ok", "time_ms": time_ms, "pool_length_m": 50}
        return await competitions.publish_result(
            uow,
            plugins,
            competitions.NewResult(event.id, athlete_id, rank, payload, 1, "https://example.org/r"),
            EDITOR,
        )


@pytest.fixture
async def world(db: Database, plugins: PluginRegistry) -> World:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
    farida = await _register(db, ("فريدة", "Farida"), ("كمال", "Kamal"), date(2000, 1, 15))
    jana = await _register(db, ("جنى", "Jana"), ("عادل", "Adel"), date(TODAY.year - 14, 6, 1))
    on = date(TODAY.year, 3, 1)
    old = await _publish(db, plugins, farida.id, 57_100, 2, on)
    await _publish(db, plugins, jana.id, 58_400, 3, on)
    retracted = await _publish(db, plugins, jana.id, 59_000, 4, on)
    async with unit_of_work(db) as uow:
        fixed = await competitions.correct_result(
            uow,
            plugins,
            old.id,
            competitions.ResultCorrection(
                1, {"status": "ok", "time_ms": 56_900, "pool_length_m": 50}
            ),
            EDITOR,
        )
        await competitions.retract_result(uow, plugins, retracted.id, "wrong swimmer", EDITOR)
        club = await athletes.register_organization(
            uow, athletes.OrganizationType.CLUB, "نادي سموحة", "Smouha SC"
        )
        await athletes.add_affiliation(
            uow,
            farida.id,
            organization_id=club.id,
            sport_key="swimming",
            valid_from=date(2020, 9, 1),
            valid_to=None,
            actor=EDITOR,
        )
        meet = await competitions.get_event(uow, old.event_id)
    key = rankings.RankingKey("swimming", "100_free_lcm", "senior_women", THIS_SEASON)
    async with unit_of_work(db) as uow:
        await rankings.rebuild_ranking(uow, plugins, key)
        await rankings.rebuild_records(
            uow, plugins, rankings.RecordKey("swimming", "100_free_lcm", "senior_women")
        )
    return World(farida, jana, old, fixed, retracted, old.event_id, meet.competition_id)


@pytest.fixture
async def client(
    db: Database, postgres_url: str, plugins: PluginRegistry, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[TestClient]:
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    app = create_app(
        Settings(),
        plugins=plugins,
        token_verifier=TestIssuer().verifier(),
        session_store=MemorySessionStore(),
    )
    with TestClient(app, follow_redirects=False) as http:
        yield http


def ok(response: Any) -> dict[str, Any]:
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


# ---------------------------------------------------------------- sports and schemas


async def test_sports_in_the_language_asked_for(client: TestClient) -> None:
    english = ok(client.get("/v1/sports"))
    arabic = ok(client.get("/v1/sports", headers={"Accept-Language": "ar-EG,ar;q=0.9"}))

    squash = next(s for s in english["items"] if s["key"] == "squash")
    assert (squash["name_ar"], squash["name_en"], squash["display_name"]) == (
        "إسكواش",
        "Squash",
        "Squash",
    )
    assert squash["current_schema_version"] == 2
    assert squash["has_matches"] is True
    assert next(s for s in arabic["items"] if s["key"] == "squash")["display_name"] == "إسكواش"
    assert ok(client.get("/v1/sports?lang=ar"))["items"][0]["display_name"] != squash["key"]


async def test_a_sports_schema_and_a_missing_one(client: TestClient) -> None:
    found = ok(client.get("/v1/sports/squash/schemas/2"))
    assert found["$id"].endswith("/squash/result/2")
    assert "tier" in found["properties"]

    match = ok(client.get("/v1/sports/squash/schemas/1?kind=match"))
    assert "games" in match["properties"]

    missing = client.get("/v1/sports/squash/schemas/9")
    assert missing.status_code == 404
    assert missing.headers["content-type"] == PROBLEM_JSON
    assert missing.json()["trace_id"]


# ---------------------------------------------------------------- athletes


async def test_an_adults_profile(client: TestClient, world: World) -> None:
    profile = ok(client.get(f"/v1/athletes/{world.farida.slug}?lang=ar"))

    assert (profile["name_ar"], profile["name_en"]) == ("فريدة كمال", "Farida Kamal")
    assert profile["display_name"] == "فريدة كمال"
    assert profile["birth_year"] == 2000
    assert profile["sports"] == ["swimming"]
    [club] = profile["current_affiliations"]
    assert club["organization"]["display_name"] == "نادي سموحة"
    [latest] = profile["latest_results"]  # the correction, not the result it replaced
    assert latest["id"] == str(world.fixed.id)
    assert latest["supersedes"] == str(world.old.id)
    assert profile["rankings"] == [
        {
            "sport": "swimming",
            "discipline": "100_free_lcm",
            "category": "senior_women",
            "season": THIS_SEASON,
            "rank": 1,
        }
    ]
    [record] = profile["records"]
    assert record["performance"] == {"value": 56900.0, "unit": "ms"}


async def test_no_date_of_birth_is_ever_public_and_none_at_all_for_minors(
    client: TestClient, world: World
) -> None:
    adult = client.get(f"/v1/athletes/{world.farida.slug}")
    minor = client.get(f"/v1/athletes/{world.jana.slug}")

    assert minor.json()["birth_year"] is None
    for response in (adult, minor):
        assert "birth_date" not in response.text
        assert "-01-15" not in response.text


async def test_a_merged_athlete_redirects_to_the_one_they_were_merged_into(
    client: TestClient, db: Database, world: World
) -> None:
    async with db.engine.begin() as connection:
        await connection.execute(
            text("UPDATE athlete SET status = 'merged', merged_into_id = :into WHERE id = :id"),
            {"into": world.farida.id, "id": world.jana.id},
        )

    response = client.get(f"/v1/athletes/{world.jana.slug}/results?limit=5")

    assert response.status_code == 301
    assert response.headers["location"] == f"/v1/athletes/{world.farida.slug}/results?limit=5"


async def test_an_athletes_results_page_by_page(client: TestClient, world: World) -> None:
    first = ok(client.get(f"/v1/athletes/{world.jana.slug}/results?limit=1"))
    assert len(first["items"]) == 1
    assert first["next_cursor"] is None  # the retracted result is not a result any more

    assert ok(client.get(f"/v1/athletes/{world.jana.slug}/results?sport=squash"))["items"] == []
    assert client.get("/v1/athletes/nobody").status_code == 404


# ---------------------------------------------------------------- competitions, events, results


async def test_competitions_their_events_and_the_placings(client: TestClient, world: World) -> None:
    listed = ok(client.get("/v1/competitions?sport=swimming&country=EGY"))
    [meet] = listed["items"]
    assert meet["id"] == str(world.competition_id)
    assert meet["display_name"] == "National Championships"

    detail = ok(client.get(f"/v1/competitions/{world.competition_id}"))
    [event] = detail["events"]
    assert event == event | {"discipline": "100_free_lcm", "category": "senior_women"}

    placings = ok(client.get(f"/v1/events/{world.event_id}/results"))
    assert [(r["rank"], r["athlete"]["slug"]) for r in placings["items"]] == [
        (1, world.farida.slug),
        (3, world.jana.slug),
    ]
    assert placings["items"][0]["source_url"] == "https://example.org/r"
    assert ok(client.get("/v1/competitions?sport=squash"))["items"] == []
    assert client.get("/v1/competitions?level=galactic").status_code == 422


async def test_a_result_keeps_its_correction_chain_public(client: TestClient, world: World) -> None:
    old = ok(client.get(f"/v1/results/{world.old.id}"))
    fixed = ok(client.get(f"/v1/results/{world.fixed.id}"))
    retracted = ok(client.get(f"/v1/results/{world.retracted.id}"))

    assert (old["status"], old["superseded_by"]) == ("superseded", str(world.fixed.id))
    assert (fixed["status"], fixed["supersedes"]) == ("published", str(world.old.id))
    assert (retracted["status"], retracted["retraction_reason"]) == ("retracted", "wrong swimmer")
    assert client.get(f"/v1/results/{UUID(int=7)}").status_code == 404


# ---------------------------------------------------------------- rankings and records


async def test_the_current_seasons_ranking(client: TestClient, world: World) -> None:
    found = ok(client.get("/v1/rankings/swimming/100_free_lcm/senior_women"))

    assert found["season"] == THIS_SEASON
    assert [(r["rank"], r["athlete"]["slug"]) for r in found["items"]] == [
        (1, world.farida.slug),
        (2, world.jana.slug),
    ]
    assert (
        ok(client.get("/v1/rankings/swimming/100_free_lcm/senior_women?season=1999"))["items"] == []
    )
    assert client.get("/v1/rankings/swimming/100_free_lcm/u99_girls").status_code == 404
    assert client.get("/v1/rankings/curling/x/y").status_code == 404


async def test_records_now_and_with_their_history(client: TestClient, world: World) -> None:
    now = ok(client.get("/v1/records/swimming"))
    history = ok(client.get("/v1/records/swimming?include_history=true"))

    [record] = now["items"]
    assert record["athlete"]["slug"] == world.farida.slug
    assert record["current"] is True
    assert len(history["items"]) >= 1
    assert ok(client.get("/v1/records/squash"))["items"] == []


# ---------------------------------------------------------------- caching


async def test_answers_are_cacheable_and_revalidate_with_their_etag(
    client: TestClient, world: World
) -> None:
    first = client.get(f"/v1/athletes/{world.farida.slug}")
    etag = first.headers["etag"]
    assert etag.startswith('W/"')
    assert first.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=300"

    again = client.get(f"/v1/athletes/{world.farida.slug}", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.content == b""

    arabic = client.get(f"/v1/athletes/{world.farida.slug}?lang=ar")
    assert arabic.headers["etag"] != etag  # another representation, another tag
    assert client.get("/v1/sports").headers["cache-control"].startswith("public, max-age=3600")
