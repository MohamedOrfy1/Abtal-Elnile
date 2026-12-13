"""A curator signs in to the console through the compose stack's real Keycloak (build step 12).

The test plays the browser: it follows the console's redirect to Keycloak's login page, submits
the local curator's password there, and brings Keycloak's redirect (with its one-time code) back
to the console, exactly as a browser would. The session then lives in the stack's Redis.
"""

import html
import re
from collections.abc import Iterator
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from abtal.app import create_app
from abtal.platform.settings import Settings
from tests.e2e.conftest import ISSUER, REDIS_PORT

pytestmark = pytest.mark.e2e

LOGIN_FORM = re.compile(r'<form[^>]*\bid="kc-form-login"[^>]*>')
ACTION = re.compile(r'\baction="([^"]+)"')


@pytest.fixture(scope="module")
def console(database_url: str) -> Iterator[TestClient]:
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("ABTAL_DATABASE_URL", database_url)
    monkeypatch.setenv("ABTAL_OIDC_ISSUER", ISSUER)
    monkeypatch.setenv("ABTAL_REDIS_URL", f"redis://localhost:{REDIS_PORT}/0")
    try:
        with TestClient(create_app(Settings()), follow_redirects=False) as http:
            yield http
    finally:
        monkeypatch.undo()


def _log_in_at_keycloak(authorization_url: str, username: str) -> str:
    """What a browser does at Keycloak: open the login page, post the form; the redirect back."""
    with httpx2.Client(follow_redirects=False, timeout=10) as browser:
        login_page = browser.get(authorization_url)
        assert login_page.status_code == 200, login_page.text[:500]
        form = LOGIN_FORM.search(login_page.text)
        assert form, "Keycloak's login form not found: has the login theme changed?"
        action = ACTION.search(form.group(0))
        assert action
        # Keycloak marks its login cookies Secure. Browsers still send them to http://localhost
        # (a secure context to them); an HTTP client doesn't, so we send them as a browser would.
        cookies = "; ".join(f"{name}={value}" for name, value in browser.cookies.items())
        back = browser.post(
            html.unescape(action.group(1)),
            data={"username": username, "password": username},  # local passwords = usernames
            headers={"Cookie": cookies},
        )
    assert back.status_code == 302, back.text[:500]
    location: str = back.headers["location"]
    return location


def test_a_curator_signs_in_and_out_through_keycloak(console: TestClient) -> None:
    to_keycloak = console.get("/console/sign-in", params={"next": "/console/upload"})
    assert to_keycloak.status_code == 303

    back_to_us = urlsplit(_log_in_at_keycloak(to_keycloak.headers["location"], "curator"))
    assert f"{back_to_us.scheme}://{back_to_us.netloc}{back_to_us.path}" == (
        "http://localhost:8000/console/auth/callback"
    )
    assert "code" in parse_qs(back_to_us.query)

    signed_in = console.get(f"{back_to_us.path}?{back_to_us.query}")
    assert signed_in.status_code == 303, signed_in.text
    assert signed_in.headers["location"] == "/console/upload"

    page = console.get("/console/upload")
    assert page.status_code == 200
    assert "curator" in page.text
    assert "رفع نتائج من ملف CSV" in page.text

    csrf = re.search(r'name="csrf_token" value="([^"]+)"', page.text)
    assert csrf
    signed_out = console.post("/console/sign-out", data={"csrf_token": csrf.group(1)})
    assert signed_out.status_code == 303
    assert signed_out.headers["location"].startswith(f"{ISSUER}/protocol/openid-connect/logout?")
    assert console.get("/console/upload").status_code == 303  # the session is gone
