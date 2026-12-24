"""The curation API over HTTP (real Postgres, tokens from a test issuer): sign-in, the slice from
upload to publication, and the problems a client sees when a rule says no."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response

from abtal.app import create_app
from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.platform.db import Database
from abtal.platform.http.problems import PROBLEM_JSON, PROBLEM_TYPE_BASE
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.tokens import TestIssuer

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

KEYCLOAK = TestIssuer()
CURATOR = KEYCLOAK.token("kc-curator", ["curator"])
EDITOR = KEYCLOAK.token("kc-editor", ["editor", "curator"])
OTHER_EDITOR = KEYCLOAK.token("kc-editor-2", ["editor", "curator"])

HEADER = (
    "source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    "athlete_name_en,placement_round"
)
ROW = "r{n},https://egsquash.example/nats,National Championships 2026,2026-10-14,singles,senior_women,{n},Player {n},QF"  # noqa: E501


def csv(*numbers: int) -> bytes:
    return "\n".join([HEADER, *(ROW.format(n=n) for n in numbers)]).encode()


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
async def client(
    db: Database, postgres_url: str, plugins: PluginRegistry, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[TestClient]:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    app = create_app(Settings(), plugins=plugins, token_verifier=KEYCLOAK.verifier())
    with TestClient(app) as http:
        yield http


def upload(
    client: TestClient, content: bytes, token: str = CURATOR, sport: str = "squash"
) -> Response:
    return client.post(
        "/curation/v1/batches",
        data={"sport": sport},
        files={"file": ("nationals.csv", content, "text/csv")},
        headers=auth(token),
    )


async def uploaded_and_staged(
    client: TestClient, db: Database, plugins: PluginRegistry, *numbers: int, token: str = CURATOR
) -> list[dict[str, Any]]:
    batch_id = upload(client, csv(*numbers), token).json()["id"]
    async with unit_of_work(db) as uow:  # what the worker does when the upload event arrives
        await curation.stage_batch(uow, plugins, UUID(batch_id))
    page = client.get(f"/curation/v1/staged-results?batch={batch_id}", headers=auth(CURATOR))
    items: list[dict[str, Any]] = page.json()["items"]
    return items


def new_athlete(client: TestClient, staged_id: str, token: str = CURATOR) -> Response:
    body = {"new_athlete": {"given_name_en": "Salma", "family_name_en": "Nabil", "gender": "f"}}
    return client.post(
        f"/curation/v1/staged-results/{staged_id}/match", json=body, headers=auth(token)
    )


def assert_problem(response: Response, status: int, slug: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    assert response.headers["content-type"] == PROBLEM_JSON
    problem: dict[str, Any] = response.json()
    assert problem["type"] == PROBLEM_TYPE_BASE + slug
    assert problem["trace_id"]
    return problem


# ---------------------------------------------------------------- sign-in


async def test_curation_needs_a_token(client: TestClient) -> None:
    response = client.get("/curation/v1/staged-results")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="abtal"'
    assert response.headers["content-type"] == PROBLEM_JSON


async def test_a_bad_token_is_refused_with_the_reason(client: TestClient) -> None:
    expired = KEYCLOAK.token("kc-curator", lifetime_s=-120)

    response = client.get("/curation/v1/staged-results", headers=auth(expired))

    assert response.status_code == 401
    assert 'error="invalid_token"' in response.headers["www-authenticate"]
    assert "expired" in response.json()["detail"]


# ---------------------------------------------------------------- the slice


async def test_upload_review_and_publish_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    accepted = upload(client, csv(1))
    assert accepted.status_code == 202
    assert accepted.json()["status"] == "received"

    [row] = await uploaded_and_staged(client, db, plugins, 2)
    batch = client.get(f"/curation/v1/batches/{row['batch_id']}", headers=auth(CURATOR)).json()
    matched = new_athlete(client, row["id"])
    verified = client.post(f"/curation/v1/staged-results/{row['id']}/verify", headers=auth(EDITOR))
    published = client.post(
        "/curation/v1/publications", json={"staged_result_ids": [row["id"]]}, headers=auth(EDITOR)
    )
    final = client.get(f"/curation/v1/staged-results/{row['id']}", headers=auth(CURATOR)).json()

    assert (batch["status"], batch["rows"], batch["staged"]) == ("staged", 1, 1)
    assert (row["match_status"], row["review_status"]) == ("unmatched", "pending")
    assert matched.json()["match_status"] == "new"
    assert verified.json()["verified_by"] == "kc-editor"
    assert published.status_code == 200
    body = published.json()
    assert (body["published"], body["failed"]) == (1, 0)
    assert (final["review_status"], final["result_id"]) == (
        "published",
        body["items"][0]["result_id"],
    )


async def test_the_review_queue_pages_with_a_cursor(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    await uploaded_and_staged(client, db, plugins, 1, 2, 3)

    first = client.get("/curation/v1/staged-results?limit=2", headers=auth(CURATOR)).json()
    second = client.get(
        f"/curation/v1/staged-results?limit=2&cursor={first['next_cursor']}", headers=auth(CURATOR)
    ).json()

    assert [i["external_key"] for i in first["items"] + second["items"]] == [
        "csv:squash:r1",
        "csv:squash:r2",
        "csv:squash:r3",
    ]
    assert second["next_cursor"] is None


# ---------------------------------------------------------------- problems


async def test_verifying_your_own_entry_is_the_documented_problem(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1, token=EDITOR)
    new_athlete(client, row["id"], EDITOR)

    response = client.post(f"/curation/v1/staged-results/{row['id']}/verify", headers=auth(EDITOR))

    problem = assert_problem(response, 403, "self-verification")
    assert problem["title"] == "You cannot verify a result you entered"
    assert problem["detail"].endswith("Another editor must verify it.")
    assert problem["instance"] == f"/curation/v1/staged-results/{row['id']}/verify"


async def test_curators_cannot_publish(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)

    response = client.post(
        "/curation/v1/publications", json={"staged_result_ids": [row["id"]]}, headers=auth(CURATOR)
    )

    assert_problem(response, 403, "role-required")


@pytest.mark.parametrize(
    ("content", "sport"),
    [(b"source_ref,rank\nr1,1", "squash"), (csv(1), "chess")],
)
async def test_unusable_uploads_are_problems(
    client: TestClient, content: bytes, sport: str
) -> None:
    assert_problem(upload(client, content, sport=sport), 422, "invalid-input")


async def test_a_row_not_ready_for_verification_is_a_conflict(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)

    response = client.post(f"/curation/v1/staged-results/{row['id']}/verify", headers=auth(EDITOR))

    assert_problem(response, 409, "not-ready")


async def test_a_publication_lists_what_failed_and_why(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)

    body = client.post(
        "/curation/v1/publications", json={"staged_result_ids": [row["id"]]}, headers=auth(EDITOR)
    ).json()

    assert (body["published"], body["failed"]) == (0, 1)
    [item] = body["items"]
    assert (item["status"], item["problem"]["type"], item["problem"]["status"]) == (
        "failed",
        PROBLEM_TYPE_BASE + "invalid-transition",
        409,
    )


async def test_matching_takes_an_athlete_or_new_details_not_both(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)

    response = client.post(
        f"/curation/v1/staged-results/{row['id']}/match", json={}, headers=auth(CURATOR)
    )

    assert response.status_code == 422


async def test_an_unknown_staged_result_is_not_found(client: TestClient) -> None:
    response = client.get(
        "/curation/v1/staged-results/0193f1c4-0000-7000-8000-000000000001", headers=auth(CURATOR)
    )

    assert_problem(response, 404, "not-found")


# ---------------------------------------------------------------- corrections and retractions


async def published_result(client: TestClient, db: Database, plugins: PluginRegistry) -> str:
    [row] = await uploaded_and_staged(client, db, plugins, 1)
    new_athlete(client, row["id"])
    client.post(f"/curation/v1/staged-results/{row['id']}/verify", headers=auth(EDITOR))
    body = client.post(
        "/curation/v1/publications", json={"staged_result_ids": [row["id"]]}, headers=auth(EDITOR)
    ).json()
    result_id: str = body["items"][0]["result_id"]
    return result_id


async def test_an_editor_corrects_then_retracts_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    original = await published_result(client, db, plugins)
    correction = {"rank": 1, "payload": {"placement_round": "SF"}, "reason": "wrong round"}

    corrected = client.post(
        f"/curation/v1/results/{original}/corrections", json=correction, headers=auth(EDITOR)
    )
    retracted = client.post(
        f"/curation/v1/results/{corrected.json()['id']}/retraction",
        json={"reason": "event annulled"},
        headers=auth(OTHER_EDITOR),
    )
    again = client.post(
        f"/curation/v1/results/{original}/retraction",
        json={"reason": "x"},
        headers=auth(EDITOR),
    )

    assert corrected.status_code == 201, corrected.text
    body = corrected.json()
    assert (body["supersedes_id"], body["status"], body["payload"]) == (
        original,
        "published",
        {"placement_round": "SF"},
    )
    assert body["performance"] == {"value": 3, "unit": "placement", "direction": "lower_is_better"}
    assert retracted.status_code == 200, retracted.text
    assert (retracted.json()["status"], retracted.json()["retraction_reason"]) == (
        "retracted",
        "event annulled",
    )
    assert_problem(again, 409, "invalid-transition")


async def test_curators_cannot_correct_results(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    original = await published_result(client, db, plugins)
    correction = {"rank": 2, "payload": {"placement_round": "F"}, "reason": "wrong"}

    response = client.post(
        f"/curation/v1/results/{original}/corrections", json=correction, headers=auth(CURATOR)
    )

    assert_problem(response, 403, "role-required")


async def test_correcting_an_unknown_result_is_not_found(client: TestClient) -> None:
    response = client.post(
        "/curation/v1/results/0193f1c4-0000-7000-8000-000000000001/retraction",
        json={"reason": "x"},
        headers=auth(EDITOR),
    )

    assert_problem(response, 404, "not-found")


# ---------------------------------------------------------------- bulk curation


SOURCED = (
    "source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    "athlete_name_en,athlete_external_id,placement_round\n"
    "s1,https://egsquash.example/open,Open 1,2026-10-01,singles,senior_men,1,Mostafa Asal,enwiki:Mostafa_Asal,W\n"  # noqa: E501
    "s2,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,1,Mostafa Asal,enwiki:Mostafa_Asal,W\n"  # noqa: E501
    "s3,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,2,Ali Farag,enwiki:Ali_Farag,F\n"  # noqa: E501
)


UNSOURCED = (
    "source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    "athlete_name_en,athlete_external_id,placement_round\n"
    "u1,https://egsquash.example/open,Open 1,2026-10-01,singles,senior_men,1,Youssef Ibrahim,,W\n"
    "u2,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,2,Youssef Ibrahim,,F\n"
    "u3,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,3,Salah,,SF\n"
)


async def test_create_athletes_from_names_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    batch_id = upload(client, UNSOURCED.encode()).json()["id"]
    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, UUID(batch_id))

    groups = client.get(f"/curation/v1/name-athletes?batch={batch_id}", headers=auth(CURATOR))
    assert groups.status_code == 200, groups.text
    found = {g["name_en"]: g for g in groups.json()}
    assert (found["Youssef Ibrahim"]["rows"], found["Youssef Ibrahim"]["blocked"]) == (2, None)
    assert "one word" in found["Salah"]["blocked"]

    keys = [found["Youssef Ibrahim"]["key"], found["Salah"]["key"]]
    matched = client.post(
        "/curation/v1/name-athletes/matches",
        json={"batch": batch_id, "keys": keys},
        headers=auth(CURATOR),
    )
    nothing = client.post(
        "/curation/v1/name-athletes/matches", json={"keys": []}, headers=auth(CURATOR)
    )

    assert matched.status_code == 200, matched.text
    body = matched.json()
    assert (body["athletes_created"], body["rows_matched"]) == (1, 2)
    assert [s["name"] for s in body["skipped"]] == ["Salah"]
    assert nothing.status_code == 422


async def test_create_athletes_and_approve_all_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    batch_id = upload(client, SOURCED.encode()).json()["id"]
    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, UUID(batch_id))

    groups = client.get(f"/curation/v1/source-athletes?batch={batch_id}", headers=auth(CURATOR))
    matched = client.post(
        "/curation/v1/source-athletes/matches", json={"batch": batch_id}, headers=auth(CURATOR)
    )
    approved = client.post("/curation/v1/approvals", json={"batch": batch_id}, headers=auth(EDITOR))

    assert groups.status_code == 200, groups.text
    assert [(g["external_id"], g["rows"], g["unmatched"]) for g in groups.json()] == [
        ("enwiki:Mostafa_Asal", 2, 2),
        ("enwiki:Ali_Farag", 1, 1),
    ]
    assert matched.json() == {
        "athletes_created": 2,
        "athletes_linked": 0,
        "rows_matched": 3,
        "skipped": [],
    }
    assert approved.json() == {
        "verified": 3,
        "published": 3,
        "skipped": {},
        "failed": [],
        "remaining": 0,
    }


async def test_only_editors_approve_all(client: TestClient) -> None:
    assert_problem(
        client.post("/curation/v1/approvals", json={}, headers=auth(CURATOR)), 403, "role-required"
    )


async def test_a_bulk_scope_takes_only_known_fields(client: TestClient) -> None:
    response = client.post(
        "/curation/v1/approvals", json={"everything": True}, headers=auth(EDITOR)
    )

    assert response.status_code == 422


# ---------------------------------------------------------------- the audit log


async def test_editors_read_the_audit_log_newest_first_with_filters(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)
    new_athlete(client, row["id"])

    everything = client.get("/curation/v1/audit", headers=auth(EDITOR))
    one_row = client.get(
        f"/curation/v1/audit?entity_type=staged_result&entity_id={row['id']}",
        headers=auth(EDITOR),
    )
    by_curator = client.get("/curation/v1/audit?actor=kc-curator&limit=1", headers=auth(EDITOR))
    older = client.get(
        f"/curation/v1/audit?actor=kc-curator&limit=1&cursor={by_curator.json()['next_cursor']}",
        headers=auth(EDITOR),
    )
    nobody = client.get("/curation/v1/audit?actor=kc-nobody", headers=auth(EDITOR))
    backwards = client.get(
        "/curation/v1/audit?since=2026-12-02T00:00:00Z&until=2026-12-01T00:00:00Z",
        headers=auth(EDITOR),
    )

    assert everything.status_code == 200, everything.text
    ids = [entry["id"] for entry in everything.json()["items"]]
    assert ids == sorted(ids, reverse=True)
    [matched] = one_row.json()["items"]
    assert matched["action"] == "staged_result.matched"
    assert matched["actor"]["id"] == "kc-curator"
    assert matched["after"]["match_status"] == "new"
    assert len(by_curator.json()["items"]) == 1
    assert older.json()["items"][0]["id"] < by_curator.json()["items"][0]["id"]
    assert nobody.json() == {"items": [], "next_cursor": None}
    assert_problem(backwards, 422, "invalid-input")


async def test_only_editors_read_the_audit_log(client: TestClient) -> None:
    assert_problem(client.get("/curation/v1/audit", headers=auth(CURATOR)), 403, "role-required")


async def test_a_curator_fixes_a_row_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)

    fixed = client.patch(
        f"/curation/v1/staged-results/{row['id']}",
        json={"competition_name_en": "  Nationals 2026 ", "rank": 2},
        headers=auth(CURATOR),
    )
    unknown = client.patch(
        f"/curation/v1/staged-results/{row['id']}", json={"athlete": "x"}, headers=auth(CURATOR)
    )

    assert fixed.status_code == 200, fixed.text
    assert (fixed.json()["competition_name_en"], fixed.json()["rank"]) == ("Nationals 2026", 2)
    assert fixed.json()["edited_by"] == ["kc-curator"]
    assert unknown.status_code == 422


# ---------------------------------------------------------------- merging athletes


async def test_an_editor_merges_athletes_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)
    survivor = new_athlete(client, row["id"]).json()["athlete_id"]
    [other] = await uploaded_and_staged(client, db, plugins, 2)
    duplicate = new_athlete(client, other["id"]).json()["athlete_id"]

    refused = client.post(
        f"/curation/v1/athletes/{duplicate}/merge",
        json={"into_athlete_id": survivor, "reason": "same player"},
        headers=auth(CURATOR),
    )
    merged = client.post(
        f"/curation/v1/athletes/{duplicate}/merge",
        json={"into_athlete_id": survivor, "reason": "same player"},
        headers=auth(EDITOR),
    )
    again = client.post(
        f"/curation/v1/athletes/{duplicate}/merge",
        json={"into_athlete_id": survivor, "reason": "same player"},
        headers=auth(EDITOR),
    )

    assert_problem(refused, 403, "role-required")
    assert merged.status_code == 200, merged.text
    assert merged.json() == {
        "into_athlete_id": survivor,
        "results_moved": 0,
        "staged_results_moved": 1,
    }
    assert_problem(again, 409, "athlete-merged")


# ---------------------------------------------------------------- entering a result by hand


async def test_a_curator_enters_a_result_over_http(client: TestClient) -> None:
    row = {
        "source_url": "https://egsquash.example/nats",
        "competition_name_en": "National Championships 2026",
        "event_date": "2026-10-14",
        "discipline": "singles",
        "category": "senior_women",
        "rank": "2",
        "athlete_name_en": "Salma Nabil",
        "placement_round": "F",
    }

    entered = client.post(
        "/curation/v1/staged-results", json={"sport": "squash", "row": row}, headers=auth(CURATOR)
    )
    refused = client.post(
        "/curation/v1/staged-results",
        json={"sport": "squash", "row": {**row, "rank": "second"}},
        headers=auth(CURATOR),
    )

    assert entered.status_code == 201, entered.text
    assert entered.json()["entered_by"] == "kc-curator"
    problem = assert_problem(refused, 422, "invalid-entry")
    assert {"pointer": "#/row/rank", "detail": problem["errors"][0]["detail"]} in problem["errors"]


# ---------------------------------------------------------------- editing athletes


async def test_a_curator_edits_an_athlete_over_http(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    [row] = await uploaded_and_staged(client, db, plugins, 1)
    athlete_id = new_athlete(client, row["id"]).json()["athlete_id"]

    edited = client.patch(
        f"/curation/v1/athletes/{athlete_id}",
        json={
            "given_name_ar": "سلمى",
            "family_name_ar": "نبيل",
            "given_name_en": "Salma",
            "family_name_en": "Nabil",
            "birth_date": "2004-05-06",
            "add_aliases": [{"name": "Selma Nabeel", "lang": "en"}],
        },
        headers=auth(CURATOR),
    )
    cleared = client.patch(
        f"/curation/v1/athletes/{athlete_id}", json={"birth_date": None}, headers=auth(CURATOR)
    )
    half_named = client.patch(
        f"/curation/v1/athletes/{athlete_id}",
        json={"given_name_en": "Salma"},
        headers=auth(CURATOR),
    )
    async with unit_of_work(db) as uow:
        names = await athletes.alias_names(uow, UUID(athlete_id))

    assert edited.status_code == 200, edited.text
    assert (edited.json()["name_ar"], edited.json()["birth_date"]) == ("سلمى نبيل", "2004-05-06")
    assert cleared.json()["birth_date"] is None
    assert cleared.json()["name_ar"] == "سلمى نبيل"  # left out: kept
    assert "Selma Nabeel" in names
    assert_problem(half_named, 422, "invalid-athlete")
