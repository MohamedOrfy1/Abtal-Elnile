"""ETags and Cache-Control on public answers (RFC 9110 weak comparison)."""

import pytest
from fastapi import FastAPI, Request, Response
from fastapi.testclient import TestClient
from pydantic import BaseModel

from abtal.platform.http.caching import cached_json

pytestmark = pytest.mark.unit


class Body(BaseModel):
    name: str


app = FastAPI()


@app.get("/model")
async def model(request: Request) -> Response:
    return cached_json(request, Body(name="نور"), max_age_s=60, stale_s=30)


@app.get("/dict")
async def raw(request: Request) -> Response:
    return cached_json(request, {"type": "object"}, max_age_s=86400)


client = TestClient(app)


def test_headers_and_body() -> None:
    response = client.get("/model")
    assert response.json() == {"name": "نور"}
    assert response.headers["cache-control"] == "public, max-age=60, stale-while-revalidate=30"
    assert response.headers["vary"] == "Accept-Language"
    assert response.headers["etag"].startswith('W/"')
    assert client.get("/dict").headers["cache-control"].endswith("stale-while-revalidate=86400")


@pytest.mark.parametrize(
    "sent",
    [
        "{etag}",
        "{strong}",
        '"other", {etag}',
        "*",
    ],
)
def test_a_matching_if_none_match_gets_304(sent: str) -> None:
    etag = client.get("/model").headers["etag"]
    header = sent.format(etag=etag, strong=etag.removeprefix("W/"))

    response = client.get("/model", headers={"If-None-Match": header})

    assert response.status_code == 304
    assert response.headers["etag"] == etag


def test_another_tag_gets_the_body() -> None:
    assert client.get("/model", headers={"If-None-Match": 'W/"stale"'}).status_code == 200
