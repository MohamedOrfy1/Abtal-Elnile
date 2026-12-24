"""The curator console over HTTP (real Postgres and Redis; Keycloak's token endpoint faked): signing
in and out, sessions and CSRF, and the slice from upload to publication through the pages."""

import re
from collections.abc import AsyncIterator, Iterator
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx2
import pytest
import redis
from fastapi.testclient import TestClient

from abtal.app import create_app
from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.events import Actor
from abtal.platform.oidc import OidcClient
from abtal.platform.sessions import RedisSessionStore
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.registry import PluginRegistry, load_registry
from tests.tokens import ISSUER, TestIssuer

pytestmark = [pytest.mark.integration, pytest.mark.anyio]

KEYCLOAK = TestIssuer()
CSV = (
    b"source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    b"athlete_name_en,placement_round\n"
    b"r1,https://egsquash.example/nats,National Championships 2026,2026-10-14,singles,"
    b"senior_women,1,Salma Nabil,W\n"
)
# Who each authorization code ("code-<who>") or refresh token ("rt-<who>") stands for. A grant
# with "-short" gives a token that is already due for refresh; "-revoked", a refresh token
# Keycloak will refuse.
PEOPLE = {
    "curator": ("kc-curator", ["curator"]),
    "editor": ("kc-editor", ["editor", "curator"]),
    "fan": ("kc-fan", []),
}


def fake_keycloak(request: httpx2.Request) -> httpx2.Response:
    """Keycloak's token endpoint: codes and refresh tokens name who they are for."""
    form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
    assert form["client_secret"] == "abtal-web-local-secret"
    grant = form.get("code") or form.get("refresh_token", "")
    who = grant.removeprefix("code-").removeprefix("rt-").split("-")[0]
    if grant == "rt-revoked" or who not in PEOPLE:
        return httpx2.Response(400, json={"error": "invalid_grant"})
    subject, roles = PEOPLE[who]
    lifetime = 0 if "-short" in grant else 300
    return httpx2.Response(
        200,
        json={
            "access_token": KEYCLOAK.token(subject, roles, username=who, lifetime_s=60),
            "expires_in": lifetime,
            "refresh_token": "rt-revoked" if "-revoked" in grant else f"rt-{who}",
            "id_token": f"id-{who}",
        },
    )


@pytest.fixture
def plugins() -> PluginRegistry:
    return load_registry()


@pytest.fixture
def redis_client(redis_url: str) -> Iterator[redis.Redis]:
    client = redis.Redis.from_url(redis_url)
    client.flushdb()
    yield client
    client.close()


@pytest.fixture
async def client(
    *,
    db: Database,
    postgres_url: str,
    redis_url: str,
    redis_client: redis.Redis,
    plugins: PluginRegistry,
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[TestClient]:
    async with unit_of_work(db) as uow:
        await competitions.sync_catalog(uow, plugins)
    monkeypatch.setenv("ABTAL_DATABASE_URL", postgres_url)
    oidc = OidcClient(
        issuer=ISSUER,
        client_id="abtal-web",
        client_secret="abtal-web-local-secret",
        redirect_uri="http://localhost:8000/console/auth/callback",
        http=httpx2.AsyncClient(transport=httpx2.MockTransport(fake_keycloak)),
    )
    app = create_app(
        Settings(),
        plugins=plugins,
        token_verifier=KEYCLOAK.verifier(),
        session_store=RedisSessionStore.from_url(redis_url),
        oidc=oidc,
    )
    with TestClient(app, follow_redirects=False) as http:
        yield http


def sign_in(client: TestClient, code: str, next_path: str = "/console/queue") -> httpx2.Response:
    to_keycloak = client.get("/console/sign-in", params={"next": next_path})
    state = parse_qs(urlsplit(to_keycloak.headers["location"]).query)["state"][0]
    return client.get("/console/auth/callback", params={"code": code, "state": state})


def as_(client: TestClient, who: str) -> None:
    client.cookies.clear()
    assert sign_in(client, f"code-{who}").status_code == 303


def csrf(client: TestClient) -> str:
    page = client.get("/console/upload")
    found = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert found, page.text
    return found.group(1)


HTMX = {"HX-Request": "true"}


def post(client: TestClient, path: str, htmx: bool = True, **data: Any) -> httpx2.Response:
    headers = {**HTMX, "X-CSRF-Token": csrf(client)} if htmx else {}
    if not htmx:
        data["csrf_token"] = csrf(client)
    return client.post(path, data=data, headers=headers)


async def uploaded(client: TestClient, db: Database, plugins: PluginRegistry) -> UUID:
    """A curator's upload through the page, staged as the worker would; the staged result's ID."""
    response = client.post(
        "/console/batches",
        data={"sport": "squash", "csrf_token": csrf(client)},
        files={"file": ("nationals.csv", CSV, "text/csv")},
    )
    assert response.status_code == 303, response.text
    batch_id = UUID(response.headers["location"].rsplit("/", 1)[1])
    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, batch_id)
        [staged] = await curation.list_staged(
            uow, curation.StagedFilter(batch_id=batch_id), REVIEWER, limit=5
        )
    return staged.id


REVIEWER = Principal("kc-editor", "editor", frozenset({Role.EDITOR}))


# ---------------------------------------------------------------- signing in


async def test_pages_send_you_to_keycloak_and_back(
    client: TestClient, redis_client: redis.Redis
) -> None:
    first = client.get("/console/queue", params={"sport": "squash"})
    assert first.status_code == 303
    assert first.headers["location"] == "/console/sign-in?next=%2Fconsole%2Fqueue%3Fsport%3Dsquash"

    to_keycloak = client.get(first.headers["location"])
    url = urlsplit(to_keycloak.headers["location"])
    query = {k: v[0] for k, v in parse_qs(url.query).items()}
    assert url.path == "/realms/abtal/protocol/openid-connect/auth"
    assert query["code_challenge_method"] == "S256"
    assert query["redirect_uri"] == "http://localhost:8000/console/auth/callback"

    back = client.get(
        "/console/auth/callback", params={"code": "code-curator", "state": query["state"]}
    )
    assert back.status_code == 303
    assert back.headers["location"] == "/console/queue?sport=squash"
    cookie = back.headers["set-cookie"]
    assert "abtal_console=" in cookie
    assert all(flag in cookie for flag in ("HttpOnly", "Path=/console", "SameSite=lax"))

    page = client.get("/console/queue")
    assert page.status_code == 200
    assert 'lang="ar" dir="rtl"' in page.text
    assert "curator" in page.text

    [key] = redis_client.keys("abtal:console:session:*")
    assert client.cookies["abtal_console"].encode() not in key


async def test_htmx_is_told_to_navigate_to_sign_in(client: TestClient) -> None:
    response = client.get("/console/queue", headers=HTMX)

    assert response.status_code == 200
    assert response.headers["HX-Redirect"].startswith("/console/sign-in?next=")


async def test_a_sign_in_state_works_once(client: TestClient) -> None:
    to_keycloak = client.get("/console/sign-in")
    state = parse_qs(urlsplit(to_keycloak.headers["location"]).query)["state"][0]

    assert (
        client.get(
            "/console/auth/callback", params={"code": "code-curator", "state": state}
        ).status_code
        == 303
    )
    client.cookies.clear()
    replay = client.get("/console/auth/callback", params={"code": "code-curator", "state": state})
    assert replay.status_code == 400
    assert "abtal_console" not in client.cookies


@pytest.mark.parametrize(
    "params",
    [
        {"code": "code-curator", "state": "made-up"},
        {"error": "access_denied"},
        {"code": "code-nobody"},
    ],
)
async def test_a_failed_sign_in_says_so(client: TestClient, params: dict[str, str]) -> None:
    if "state" not in params and "error" not in params:
        to_keycloak = client.get("/console/sign-in")
        params["state"] = parse_qs(urlsplit(to_keycloak.headers["location"]).query)["state"][0]

    response = client.get("/console/auth/callback", params=params)

    assert response.status_code == 400
    assert "تعذّر تسجيل الدخول" in response.text
    assert "abtal_console" not in client.cookies


async def test_without_a_curator_role_there_is_no_session(client: TestClient) -> None:
    response = sign_in(client, "code-fan")

    assert response.status_code == 403
    assert "abtal_console" not in client.cookies


async def test_next_never_leaves_the_console(client: TestClient) -> None:
    response = sign_in(client, "code-curator", next_path="https://evil.example/")

    assert response.headers["location"] == "/console/queue"


async def test_an_expiring_token_is_refreshed(client: TestClient) -> None:
    assert sign_in(client, "code-curator-short").status_code == 303

    assert client.get("/console/queue").status_code == 200


async def test_a_refused_refresh_means_signing_in_again(
    client: TestClient, redis_client: redis.Redis
) -> None:
    assert sign_in(client, "code-curator-short-revoked").status_code == 303

    response = client.get("/console/queue")

    assert response.status_code == 303
    assert response.headers["location"].startswith("/console/sign-in")
    assert redis_client.keys("abtal:console:session:*") == []


async def test_signing_out_ends_the_session_here_and_at_keycloak(client: TestClient) -> None:
    as_(client, "curator")

    response = post(client, "/console/sign-out", htmx=False)

    assert response.status_code == 303
    logout = urlsplit(response.headers["location"])
    assert logout.path == "/realms/abtal/protocol/openid-connect/logout"
    assert parse_qs(logout.query)["id_token_hint"] == ["id-curator"]
    assert parse_qs(logout.query)["post_logout_redirect_uri"] == [
        "http://localhost:8000/console/signed-out"
    ]
    assert client.get("/console/queue").status_code == 303


async def test_posts_need_the_sessions_csrf_token(client: TestClient) -> None:
    as_(client, "editor")
    path = f"/console/staged/{UUID(int=1)}/verify"

    refused = client.post(path, headers={**HTMX, "X-CSRF-Token": "guessed"})
    assert refused.status_code == 403
    assert "انتهت صلاحية الصفحة" in refused.text

    allowed = client.post(path, headers={**HTMX, "X-CSRF-Token": csrf(client)})
    assert allowed.status_code == 404  # past the CSRF check, to an unknown staged result


# ---------------------------------------------------------------- the slice


async def test_upload_review_verify_and_publish_through_the_console(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)

    queue = client.get("/console/queue")
    assert "Salma Nabil" in queue.text
    assert f"/console/staged/{staged_id}" in queue.text

    page = client.get(f"/console/staged/{staged_id}")
    assert page.status_code == 200
    assert "National Championships 2026" in page.text
    assert "https://egsquash.example/nats" in page.text

    matched = post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        given_name_en="Salma",
        family_name_en="Nabil",
        given_name_ar="سلمى",
        family_name_ar="نبيل",
        gender="f",
    )
    assert matched.status_code == 200, matched.text
    assert matched.text.lstrip().startswith('<section id="staged"')  # the part HTMX swaps
    assert "تم ربط اللاعب" in matched.text

    curator_verifies = post(client, f"/console/staged/{staged_id}/verify")
    assert curator_verifies.status_code == 403
    assert "دورك لا يسمح بذلك" in curator_verifies.text

    as_(client, "editor")
    verified = post(client, f"/console/staged/{staged_id}/verify")
    assert verified.status_code == 200, verified.text
    assert "تم التحقق من النتيجة" in verified.text

    published = post(client, "/console/publications", staged_result_ids=str(staged_id))
    assert published.status_code == 200
    assert "نُشرت 1، ولم تُنشر 0" in published.text

    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, staged_id, REVIEWER)
    assert staged.review_status is curation.ReviewStatus.PUBLISHED
    assert staged.result_id is not None


async def test_an_editor_cannot_verify_their_own_entry(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "editor")
    staged_id = await uploaded(client, db, plugins)
    post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
    )

    response = post(client, f"/console/staged/{staged_id}/verify")

    assert response.status_code == 403
    assert "لا يمكنك التحقق من نتيجة أدخلتها بنفسك" in response.text


async def test_without_htmx_an_action_redirects_back_to_the_page(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)

    response = post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        htmx=False,
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
    )

    assert response.status_code == 303
    assert response.headers["location"] == f"/console/staged/{staged_id}?done=matched"
    assert "تم ربط اللاعب" in client.get(response.headers["location"]).text


async def test_a_bad_new_athlete_keeps_what_was_typed(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)

    response = post(
        client, f"/console/staged/{staged_id}/new-athlete", given_name_en="Salma", gender="f"
    )

    assert response.status_code == 422
    assert "بيانات اللاعب غير صالحة" in response.text
    assert 'value="Salma"' in response.text


async def test_the_batch_page_polls_until_the_rows_are_staged(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    upload = client.post(
        "/console/batches",
        data={"sport": "squash", "csrf_token": csrf(client)},
        files={"file": ("nationals.csv", CSV, "text/csv")},
    )
    batch_path = upload.headers["location"]

    waiting = client.get(batch_path)
    assert 'hx-trigger="every 2s"' in waiting.text

    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, UUID(batch_path.rsplit("/", 1)[1]))
    done = client.get(batch_path, headers=HTMX)
    assert done.text.lstrip().startswith('<section id="batch"')
    assert "hx-trigger" not in done.text
    assert "/console/queue?batch=" in done.text


async def test_a_bad_upload_is_explained_on_the_form(client: TestClient) -> None:
    as_(client, "curator")

    response = client.post(
        "/console/batches",
        data={"sport": "squash", "csrf_token": csrf(client)},
        files={"file": ("bad.csv", b"just,a,header\n", "text/csv")},
    )

    assert response.status_code == 422
    assert "لا يمكن استخدام المدخلات كما هي" in response.text
    assert "header is missing" in response.text


async def test_a_suggested_athlete_is_confirmed_with_one_click(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    async with unit_of_work(db) as uow:
        salma = await athletes.register_athlete(
            uow,
            athletes.NewAthlete(
                athletes.AthleteNames("سلمى", "نبيل", "Salma", "Nabil"), athletes.AthleteGender("f")
            ),
            Actor.system("test"),
        )
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)

    page = client.get(f"/console/staged/{staged_id}")
    assert "سلمى نبيل" in page.text
    assert f'name="athlete_id" value="{salma.id}"' in page.text

    response = post(client, f"/console/staged/{staged_id}/match", athlete_id=str(salma.id))

    assert response.status_code == 200
    assert "تم ربط اللاعب" in response.text
    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, staged_id, REVIEWER)
    assert staged.athlete_id == salma.id


async def test_an_editor_rejects_with_a_reason(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)
    as_(client, "editor")

    without = post(client, f"/console/staged/{staged_id}/reject", reason="  ")
    assert without.status_code == 422

    response = post(client, f"/console/staged/{staged_id}/reject", reason="Not on the PDF")

    assert response.status_code == 200
    assert "تم رفض النتيجة" in response.text
    assert "Not on the PDF" in response.text


async def test_a_verified_result_is_published_from_its_page(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)
    post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
    )
    as_(client, "editor")
    early = post(client, f"/console/staged/{staged_id}/publish")
    assert early.status_code == 409  # not verified yet: the outcome's error, shown on the page
    post(client, f"/console/staged/{staged_id}/verify")

    response = post(client, f"/console/staged/{staged_id}/publish")

    assert response.status_code == 200
    assert "تم نشر النتيجة" in response.text


# ---------------------------------------------------------------- language, templates, headers


async def test_switching_to_english(client: TestClient) -> None:
    as_(client, "curator")

    switched = client.get("/console/language/en", params={"next": "/console/upload"})
    assert switched.headers["location"] == "/console/upload"

    page = client.get("/console/upload")
    assert 'lang="en" dir="ltr"' in page.text
    assert "Upload results from a CSV" in page.text


async def test_each_sport_has_a_csv_template(client: TestClient) -> None:
    as_(client, "curator")

    template = client.get("/console/templates/squash.csv")
    assert template.status_code == 200
    assert template.headers["content-type"] == "text/csv; charset=utf-8"
    header, example, *_ = template.text.splitlines()
    assert header.startswith("source_ref,competition_name_en,event_date,discipline,category,rank")
    assert header.endswith("placement_round,matches_won,tier")
    assert "senior_men" in example

    assert client.get("/console/templates/curling.csv").status_code == 404


async def test_console_responses_carry_security_headers(client: TestClient) -> None:
    as_(client, "curator")

    page = client.get("/console/queue")
    assert "script-src 'self'" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert page.headers["cache-control"] == "no-store"
    assert page.headers["x-content-type-options"] == "nosniff"

    script = client.get("/console/static/htmx-2.0.4.min.js")
    assert script.status_code == 200
    assert "cache-control" not in script.headers

    assert "content-security-policy" not in client.get("/health/live").headers


async def test_sessions_expire_in_redis(client: TestClient, redis_client: redis.Redis) -> None:
    as_(client, "curator")

    [key] = redis_client.keys("abtal:console:session:*")
    assert 0 < redis_client.ttl(key) <= Settings().session_ttl_s


# ---------------------------------------------------------------- bulk actions (build step 15d)

SOURCED_CSV = (
    b"source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    b"athlete_name_en,athlete_external_id,placement_round\n"
    b"s1,https://egsquash.example/open,Open 1,2026-10-01,singles,senior_men,1,Mostafa Asal,enwiki:Mostafa_Asal,W\n"  # noqa: E501
    b"s2,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,1,Mostafa Asal,enwiki:Mostafa_Asal,W\n"  # noqa: E501
    b"s3,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,2,Salah,enwiki:Salah,F\n"  # noqa: E501
)


async def test_create_athletes_then_approve_all_from_the_queue(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    response = client.post(
        "/console/batches",
        data={"sport": "squash", "csrf_token": csrf(client)},
        files={"file": ("open.csv", SOURCED_CSV, "text/csv")},
    )
    batch_id = UUID(response.headers["location"].rsplit("/", 1)[1])
    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, batch_id)

    curators_queue = client.get(f"/console/queue?batch={batch_id}")
    assert "إنشاء اللاعبين من معرّفات المصدر" in curators_queue.text
    assert "اعتماد الكل" not in curators_queue.text  # editors only

    created = post(client, "/console/bulk/athletes", batch=str(batch_id))
    assert created.status_code == 200, created.text
    assert created.text.lstrip().startswith('<section id="queue"')
    assert "أُنشئ 1 لاعبًا، ورُبط 0، وطوبقت 2 نتيجة." in created.text
    assert "تُرك 1 للمراجعة اليدوية" in created.text
    assert "/console/queue?source=enwiki%3ASalah" in created.text

    one_source = client.get("/console/queue?source=enwiki%3ASalah")
    assert "Salah" in one_source.text
    assert "Mostafa Asal" not in one_source.text

    as_(client, "editor")
    approved = post(client, "/console/bulk/approvals", batch=str(batch_id))
    assert approved.status_code == 200, approved.text
    assert "تم التحقق من 2 ونُشرت 2، ولم تُنشر 0." in approved.text
    assert "بلا لاعب مؤكد" in approved.text


UNSOURCED_CSV = (
    b"source_ref,source_url,competition_name_en,event_date,discipline,category,rank,"
    b"athlete_name_en,athlete_external_id,placement_round\n"
    b"u1,https://egsquash.example/open,Open 1,2026-10-01,singles,senior_men,1,Youssef Ibrahim,,W\n"
    b"u2,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,2,Youssef Ibrahim,,F\n"
    b"u3,https://egsquash.example/open,Open 2,2026-10-08,singles,senior_men,3,Salah,,SF\n"
)


async def test_create_athletes_from_names_in_the_console(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    response = client.post(
        "/console/batches",
        data={"sport": "squash", "csrf_token": csrf(client)},
        files={"file": ("open.csv", UNSOURCED_CSV, "text/csv")},
    )
    batch_id = UUID(response.headers["location"].rsplit("/", 1)[1])
    async with unit_of_work(db) as uow:
        await curation.stage_batch(uow, plugins, batch_id)

    queue = client.get("/console/queue")
    assert "/console/bulk/names" in queue.text

    page = client.get("/console/bulk/names?sport=squash")
    assert page.status_code == 200, page.text
    assert "إنشاء اللاعبين من الأسماء" in page.text
    assert "Youssef Ibrahim" in page.text
    assert "the name is one word" in page.text
    boxes = re.findall(r'name="keys" value="([0-9a-f]+)"(?: [^>]*)?>', page.text)
    assert len(boxes) == 1  # Salah can't be chosen
    assert " checked" not in page.text.split('name="keys"')[1].split(">")[0]  # nothing preselected
    preselected = client.get("/console/bulk/names?sport=squash&all=1")
    assert " checked>" in preselected.text

    nothing = post(client, "/console/bulk/names", htmx=False, sport="squash")
    assert nothing.status_code == 422
    assert "لم تختر أي اسم." in nothing.text

    created = post(client, "/console/bulk/names", htmx=False, sport="squash", keys=boxes)
    assert created.status_code == 200, created.text
    assert "أُنشئ 1 لاعبًا وطوبقت 2 نتيجة." in created.text
    assert "Youssef Ibrahim" not in created.text.split("<tbody>")[-1]


async def test_a_curator_cannot_approve_all(client: TestClient) -> None:
    as_(client, "curator")

    refused = post(client, "/console/bulk/approvals")

    assert refused.status_code == 403
    assert "دورك لا يسمح بذلك" in refused.text


# ---------------------------------------------------------------- entering, fixing, correcting

ENTRY = {
    "sport": "squash",
    "competition_name_en": "National Championships 2026",
    "competition_level": "national",
    "event_date": "2026-10-14",
    "discipline": "singles",
    "category": "senior_women",
    "round": "final",
    "rank": "2",
    "source_url": "https://egsquash.example/nats",
    "athlete_name_en": "Salma Nabil",
    "placement_round": "F",
    "matches_won": "4",
}


async def test_a_result_entered_by_hand_waits_for_review(client: TestClient) -> None:
    as_(client, "curator")

    page = client.get("/console/enter?sport=fencing")
    entered = post(client, "/console/enter", htmx=False, **ENTRY)

    assert page.status_code == 200
    assert 'name="placement"' in page.text  # fencing's own fields
    assert entered.status_code == 303, entered.text
    staged = client.get(entered.headers["location"])
    assert "Salma Nabil" in staged.text
    assert "تم إدخال النتيجة" in staged.text


async def test_a_broken_entry_keeps_what_was_typed_and_marks_each_field(
    client: TestClient,
) -> None:
    as_(client, "curator")

    refused = post(
        client, "/console/enter", htmx=False, **{**ENTRY, "rank": "0", "matches_won": "x"}
    )

    assert refused.status_code == 422
    assert "لم تُحفظ النتيجة" in refused.text
    assert 'value="Salma Nabil"' in refused.text
    assert refused.text.count('class="field-error') >= 2  # the rank and matches_won


async def test_a_curator_fixes_a_row_and_its_problems_go(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)

    fixed = post(
        client,
        f"/console/staged/{staged_id}/edit",
        competition_name_en="Nationals 2026",
        rank="3",
        placement_round="SF",
        matches_won="3",
    )

    assert fixed.status_code == 200, fixed.text
    assert "تم حفظ التعديل" in fixed.text
    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, staged_id, REVIEWER)
    assert (staged.competition_name_en, staged.rank, staged.payload) == (
        "Nationals 2026",
        3,
        {"placement_round": "SF", "matches_won": 3},
    )
    assert staged.edited_by == ("kc-curator",)


async def test_an_editor_corrects_then_retracts_a_published_result(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    staged_id = await uploaded(client, db, plugins)
    post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
    )
    as_(client, "editor")
    post(client, f"/console/staged/{staged_id}/verify")
    post(client, "/console/publications", staged_result_ids=str(staged_id))

    corrected = post(
        client,
        f"/console/staged/{staged_id}/correct",
        rank="2",
        placement_round="F",
        matches_won="4",
        reason="the final was misread",
    )
    retracted = post(client, f"/console/staged/{staged_id}/retract", reason="not a real event")

    assert corrected.status_code == 200, corrected.text
    assert "تم نشر التصحيح" in corrected.text
    assert "صُححت منذ نشرها" in corrected.text
    assert retracted.status_code == 200, retracted.text
    assert "مسحوبة" in retracted.text
    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, staged_id, REVIEWER)
        first = await competitions.get_result(uow, staged.result_id)  # type: ignore[arg-type]
    assert first is not None
    assert first.status.value == "superseded"


# ---------------------------------------------------------------- athletes and the audit log


async def _salma(client: TestClient, db: Database, plugins: PluginRegistry) -> str:
    """Salma Nabil, created from the upload's row: her slug."""
    staged_id = await uploaded(client, db, plugins)
    post(
        client,
        f"/console/staged/{staged_id}/new-athlete",
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
    )
    async with unit_of_work(db) as uow:
        staged = await curation.get_staged(uow, staged_id, REVIEWER)
        assert staged.athlete_id is not None
        return (await athletes.get_athlete(uow, staged.athlete_id)).slug


async def test_a_curator_corrects_an_athlete_and_adds_a_name(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    slug = await _salma(client, db, plugins)

    found = client.get(f"/console/athletes?slug=https://abtal.example/athletes/{slug}/")
    opened = client.get(found.headers["location"])
    edited = post(
        client,
        f"/console/athletes/{slug}/edit",
        htmx=False,
        given_name_ar="سلمى",
        family_name_ar="نبيل",
        given_name_en="Salma",
        family_name_en="Nabil",
        gender="f",
        birth_date="2004-05-06",
        governorate="giza",
    )
    alias = post(client, f"/console/athletes/{slug}/alias", htmx=False, name="Selma", lang="en")
    page = client.get(f"/console/athletes/{slug}")

    assert found.headers["location"] == f"/console/athletes/{slug}"
    assert "Salma Nabil" in opened.text
    assert (edited.status_code, alias.status_code) == (303, 303)
    assert edited.headers["location"].endswith("?done=edited")
    assert "سلمى نبيل" in page.text
    assert "Selma" in page.text
    assert "دمج في لاعب آخر" not in page.text  # merging is for editors


async def test_an_editor_merges_athletes_and_reads_the_audit_log(
    client: TestClient, db: Database, plugins: PluginRegistry
) -> None:
    as_(client, "curator")
    duplicate = await _salma(client, db, plugins)
    async with unit_of_work(db) as uow:
        survivor = await athletes.register_athlete(
            uow,
            athletes.NewAthlete(
                athletes.AthleteNames(given_en="Salma", family_en="Nabeel"),
                athletes.AthleteGender.WOMEN,
            ),
            Actor.system("test"),
        )
    as_(client, "editor")

    merged = post(
        client,
        f"/console/athletes/{duplicate}/merge",
        htmx=False,
        into=survivor.slug,
        reason="same player, two spellings",
    )
    landed = client.get(merged.headers["location"])
    old = client.get(f"/console/athletes/{duplicate}")
    audit = client.get("/console/audit?entity_type=athlete")

    assert merged.status_code == 303, merged.text
    assert merged.headers["location"] == f"/console/athletes/{survivor.slug}?done=merged"
    assert "تم الدمج" in landed.text
    assert "دُمج هذا اللاعب في" in old.text
    assert audit.status_code == 200
    assert "athlete.merged" in audit.text


async def test_curators_do_not_read_the_audit_log(client: TestClient) -> None:
    as_(client, "curator")

    assert client.get("/console/audit").status_code == 403
