"""The adapter runner's polite client: robots.txt, spacing, retries, identity and a size cap.

Every test runs against a fake site (``httpx2.MockTransport``) and a fake clock, so nothing touches
the network and no test waits for real.
"""

from collections.abc import Callable
from datetime import UTC, datetime

import httpx2
import pytest

from abtal.adapter_runner.polite_client import (
    DisallowedByRobotsError,
    FetchFailedError,
    FetchPolicy,
    PoliteHttpClient,
    user_agent,
)
from abtal.sports.contracts import RateLimit

pytestmark = pytest.mark.unit

SITE = "https://en.wikipedia.org"
PAGE = f"{SITE}/wiki/2025%E2%80%9326_PSA_Squash_Tour"
WIKIPEDIA_ROBOTS = "User-agent: *\nAllow: /w/load.php?\nDisallow: /w/\nDisallow: /api/\n"
NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
ONE_EVERY_5_S = RateLimit(1, 5.0)

type Handler = Callable[[httpx2.Request], httpx2.Response]


class FakeClock:
    """Time that only moves when the client sleeps."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class FakeSite:
    """Serves robots.txt and pages from a script, and records every request."""

    def __init__(self, robots: httpx2.Response | None = None) -> None:
        self.robots = robots or httpx2.Response(200, text=WIKIPEDIA_ROBOTS)
        self.pages: dict[str, list[httpx2.Response]] = {}
        self.requests: list[httpx2.Request] = []

    def serve(self, url: str, *responses: httpx2.Response) -> None:
        self.pages[url] = list(responses)

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        url = str(request.url)
        if url.endswith("/robots.txt"):
            return self.robots
        queued = self.pages.get(url)
        if not queued:
            return httpx2.Response(404, text="no such page")
        return queued.pop(0) if len(queued) > 1 else queued[0]

    def urls(self) -> list[str]:
        return [str(request.url) for request in self.requests]


def client(
    site: Handler,
    clock: FakeClock,
    *,
    rate_limit: RateLimit = ONE_EVERY_5_S,
    max_attempts: int = 3,
    max_bytes: int = 1_000_000,
) -> PoliteHttpClient:
    policy = FetchPolicy(
        user_agent=user_agent("https://example.org/abtal-contact"),
        rate_limit=rate_limit,
        max_attempts=max_attempts,
        max_bytes=max_bytes,
    )
    return PoliteHttpClient(
        policy,
        transport=httpx2.MockTransport(site),
        clock=clock.clock,
        sleep=clock.sleep,
        now=lambda: NOW,
    )


def html(text: str = "<html>season</html>") -> httpx2.Response:
    return httpx2.Response(200, text=text, headers={"content-type": "text/html; charset=utf-8"})


def test_fetches_a_page_after_reading_robots_txt_and_says_who_it_is() -> None:
    site, clock = FakeSite(), FakeClock()
    site.serve(PAGE, html())

    with client(site, clock) as http:
        page = http.get(PAGE)

    assert (page.url, page.status, page.body, page.fetched_at) == (
        PAGE,
        200,
        b"<html>season</html>",
        NOW,
    )
    assert page.content_type.startswith("text/html")
    assert site.urls() == [f"{SITE}/robots.txt", PAGE]
    agent = site.requests[1].headers["user-agent"]
    assert agent.startswith("AbtalElNile/")
    assert "(https://example.org/abtal-contact)" in agent


def test_never_requests_a_page_robots_txt_disallows() -> None:
    site, clock = FakeSite(), FakeClock()
    forbidden = f"{SITE}/w/index.php?title=X&oldid=1"

    with client(site, clock) as http, pytest.raises(DisallowedByRobotsError):
        http.get(forbidden)

    assert site.urls() == [f"{SITE}/robots.txt"]


def test_rules_naming_us_apply_to_us() -> None:
    site, clock = (
        FakeSite(httpx2.Response(200, text="User-agent: AbtalElNile\nDisallow: /\n")),
        FakeClock(),
    )
    site.serve(PAGE, html())

    with client(site, clock) as http, pytest.raises(DisallowedByRobotsError):
        http.get(PAGE)


def test_a_missing_robots_txt_allows_everything() -> None:
    site, clock = FakeSite(httpx2.Response(404)), FakeClock()
    site.serve(PAGE, html())

    with client(site, clock) as http:
        assert http.get(PAGE).status == 200


def test_robots_txt_that_cannot_be_read_allows_nothing() -> None:
    site, clock = FakeSite(httpx2.Response(503)), FakeClock()
    site.serve(PAGE, html())

    with client(site, clock) as http, pytest.raises(DisallowedByRobotsError):
        http.get(PAGE)

    assert PAGE not in site.urls()
    assert site.urls().count(f"{SITE}/robots.txt") == 3  # retried, then given up on


def test_robots_txt_is_read_once_per_site() -> None:
    site, clock = FakeSite(), FakeClock()
    other = f"{SITE}/wiki/2024%E2%80%9325_PSA_Squash_Tour"
    site.serve(PAGE, html())
    site.serve(other, html())

    with client(site, clock) as http:
        http.get(PAGE)
        http.get(other)

    assert site.urls() == [f"{SITE}/robots.txt", PAGE, other]


def test_requests_to_a_site_are_spaced_by_the_rate_limit() -> None:
    site, clock = FakeSite(), FakeClock()
    site.serve(PAGE, html())

    with client(site, clock, rate_limit=RateLimit(1, 5.0)) as http:
        http.get(PAGE)
        http.get(PAGE)

    # robots.txt at t=0, then the page at 5 s and again at 10 s.
    assert clock.sleeps == [5.0, 5.0]


def test_a_longer_crawl_delay_wins_over_the_rate_limit() -> None:
    robots = httpx2.Response(200, text="User-agent: *\nCrawl-delay: 10\n")
    site, clock = FakeSite(robots), FakeClock()
    site.serve(PAGE, html())

    with client(site, clock, rate_limit=RateLimit(1, 2.0)) as http:
        http.get(PAGE)

    assert clock.sleeps == [10.0]


def test_a_busy_server_is_retried_as_long_as_it_asks() -> None:
    site, clock = FakeSite(), FakeClock()
    site.serve(PAGE, httpx2.Response(503, headers={"retry-after": "30"}), html())

    with client(site, clock) as http:
        assert http.get(PAGE).status == 200

    assert site.urls() == [f"{SITE}/robots.txt", PAGE, PAGE]
    assert clock.sleeps == [5.0, 30.0]  # the rate limit, then Retry-After (longer than spacing)


def test_retry_after_may_be_a_date() -> None:
    site, clock = FakeSite(), FakeClock()
    later = "Thu, 10 Dec 2026 09:01:00 GMT"  # a minute after NOW
    site.serve(PAGE, httpx2.Response(429, headers={"retry-after": later}), html())

    with client(site, clock) as http:
        http.get(PAGE)

    assert 60.0 in clock.sleeps


def test_failures_back_off_exponentially_then_give_up() -> None:
    site, clock = FakeSite(), FakeClock()
    site.serve(PAGE, httpx2.Response(500))

    with (
        client(site, clock, rate_limit=RateLimit(10, 1.0)) as http,
        pytest.raises(FetchFailedError, match="HTTP 500"),
    ):
        http.get(PAGE)

    assert site.urls().count(PAGE) == 3
    assert clock.sleeps[-2:] == [2.0, 4.0]  # after the rate limit's 0.1 s


def test_network_errors_are_retried_too() -> None:
    attempts: list[str] = []
    clock = FakeClock()

    def flaky(request: httpx2.Request) -> httpx2.Response:
        if str(request.url).endswith("/robots.txt"):
            return httpx2.Response(404)
        attempts.append(str(request.url))
        if len(attempts) < 3:
            raise httpx2.ConnectTimeout("timed out", request=request)
        return html()

    with client(flaky, clock, rate_limit=RateLimit(10, 1.0)) as http:
        assert http.get(PAGE).status == 200

    assert len(attempts) == 3


def test_a_network_that_keeps_failing_is_a_fetch_failure() -> None:
    def down(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("refused", request=request)

    with client(down, FakeClock()) as http, pytest.raises(DisallowedByRobotsError):
        http.get(PAGE)  # robots.txt can't be read, so nothing is fetched


def test_a_missing_page_is_not_retried() -> None:
    site, clock = FakeSite(), FakeClock()

    with client(site, clock) as http, pytest.raises(FetchFailedError, match="HTTP 404"):
        http.get(PAGE)

    assert site.urls().count(PAGE) == 1


def test_a_page_over_the_size_cap_is_refused() -> None:
    site, clock = FakeSite(), FakeClock()
    site.serve(PAGE, html("x" * 2_000))

    with (
        client(site, clock, max_bytes=1_000) as http,
        pytest.raises(FetchFailedError, match="larger"),
    ):
        http.get(PAGE)


@pytest.mark.parametrize("url", ["ftp://example.org/file", "file:///etc/passwd", "not a url"])
def test_only_web_pages_are_fetched(url: str) -> None:
    site = FakeSite()

    with client(site, FakeClock()) as http, pytest.raises(FetchFailedError, match="only http"):
        http.get(url)

    assert site.requests == []
