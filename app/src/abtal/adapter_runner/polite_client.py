"""The adapter runner's HTTP client: the only way a source plug-in reaches the network (ADR-007).

Polite by construction, whatever the plug-in does:

- **robots.txt** is read once per site, and a page it disallows for us is never requested. A
  missing robots.txt (4xx) allows everything, and one that can't be reached (5xx, network errors)
  allows nothing, as the robots exclusion standard (RFC 9309) says.
- **One request at a time per site**, spaced by the source's rate limit, or by robots.txt's
  crawl-delay when that is longer.
- **Retries with backoff** after timeouts, network errors, 429 and 5xx, waiting as long as
  ``Retry-After`` asks. Other errors (404...) are not retried.
- **It says who it is**: a User-Agent naming the project and how to reach whoever runs it, as
  Wikimedia's User-Agent policy asks.
- **Pages have a size cap**, so a misbehaving site can't exhaust a small adapter pod's memory.
"""

import time
import urllib.robotparser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Self
from urllib.parse import urlsplit

import httpx2
import structlog

import abtal
from abtal.sports.contracts import RateLimit, RawDocument

PRODUCT_NAME = "AbtalElNile"  # our User-Agent product name: what robots.txt rules for us would name
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
NOTHING_ALLOWED = ("User-agent: *", "Disallow: /")  # robots.txt rules when it can't be read

logger = structlog.get_logger(__name__)


def user_agent(contact: str) -> str:
    """``AbtalElNile/0.1.0 (<contact>) httpx2/2.18.1``: Wikimedia's recommended format."""
    return f"{PRODUCT_NAME}/{abtal.__version__} ({contact}) httpx2/{httpx2.__version__}"


class FetchError(Exception):
    def __init__(self, url: str, reason: str) -> None:
        self.url = url
        self.reason = reason
        super().__init__(f"{url}: {reason}")


class DisallowedByRobotsError(FetchError):
    """robots.txt doesn't let us fetch this page, or couldn't be read: the page wasn't requested."""


class FetchFailedError(FetchError):
    """The page couldn't be fetched: an error status, too large, or still failing after retries."""


@dataclass(frozen=True)
class FetchPolicy:
    user_agent: str
    rate_limit: RateLimit
    timeout_s: float = 30.0
    max_attempts: int = 4
    max_bytes: int = 20_000_000
    backoff_s: float = 2.0  # waits 2 s, 4 s, 8 s... between attempts
    max_wait_s: float = 300.0  # the longest Retry-After we honour


@dataclass
class _Site:
    robots: urllib.robotparser.RobotFileParser
    interval_s: float
    next_request_at: float = 0.0


@dataclass(frozen=True)
class _Response:
    url: str
    status: int
    headers: httpx2.Headers
    body: bytes = field(repr=False)


class PoliteHttpClient:
    """Implements the kernel's ``PoliteClient``. Synchronous: an adapter run is one job fetching
    one page at a time, so waiting is the point, not a cost."""

    def __init__(
        self,
        policy: FetchPolicy,
        *,
        transport: httpx2.BaseTransport | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self.policy = policy
        self._client = httpx2.Client(
            headers={"User-Agent": policy.user_agent},
            timeout=policy.timeout_s,
            follow_redirects=True,
            transport=transport,
        )
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._now = now or (lambda: datetime.now(UTC))
        self._sites: dict[str, _Site] = {}
        self.requests = 0  # every request sent, robots.txt and retries included

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def get(self, url: str) -> RawDocument:
        parts = urlsplit(url)
        if parts.scheme not in {"https", "http"} or not parts.netloc:
            raise FetchFailedError(url, "only http and https pages can be fetched")
        site = self._site(f"{parts.scheme}://{parts.netloc}")
        if not site.robots.can_fetch(PRODUCT_NAME, url):
            logger.warning("fetch.disallowed_by_robots", url=url)
            raise DisallowedByRobotsError(url, "robots.txt does not allow it")
        response = self._request(url, site)
        if response.status >= 400:  # noqa: PLR2004
            raise FetchFailedError(url, f"HTTP {response.status}")
        return RawDocument(
            url=response.url,
            status=response.status,
            content_type=response.headers.get("content-type", ""),
            body=response.body,
            fetched_at=self._now(),
        )

    # ---------------------------------------------------------------- robots.txt

    def _site(self, origin: str) -> _Site:
        if origin not in self._sites:
            interval = self.policy.rate_limit.per_seconds / self.policy.rate_limit.requests
            site = _Site(urllib.robotparser.RobotFileParser(f"{origin}/robots.txt"), interval)
            self._sites[origin] = site
            self._read_robots(origin, site)
            delay = site.robots.crawl_delay(PRODUCT_NAME)
            if delay is not None and float(delay) > interval:
                site.interval_s = float(delay)
                site.next_request_at += site.interval_s - interval  # the next request waits too
        return self._sites[origin]

    def _read_robots(self, origin: str, site: _Site) -> None:
        url = f"{origin}/robots.txt"
        try:
            response = self._request(url, site)
        except FetchFailedError as exc:
            logger.warning("fetch.robots_unreachable", url=url, reason=exc.reason)
            site.robots.parse(NOTHING_ALLOWED)
            return
        if response.status in RETRY_STATUSES:  # still 429 or 5xx after the retries: unreachable
            logger.warning("fetch.robots_unreachable", url=url, reason=f"HTTP {response.status}")
            site.robots.parse(NOTHING_ALLOWED)
        elif response.status >= 400:  # noqa: PLR2004 (4xx: no robots.txt, nothing forbidden)
            site.robots.parse([])
        else:
            site.robots.parse(response.body.decode("utf-8", errors="replace").splitlines())

    # ---------------------------------------------------------------- requests

    def _request(self, url: str, site: _Site) -> _Response:
        """The response, retried while it's a timeout, a network error, 429 or 5xx. After the last
        attempt an error status is returned for the caller to judge; a network failure raises."""
        policy = self.policy
        for attempt in range(1, policy.max_attempts + 1):
            self._wait_turn(site)
            try:
                response = self._send(url)
            except httpx2.TransportError as exc:  # timeouts included
                if attempt == policy.max_attempts:
                    raise FetchFailedError(
                        url, f"{type(exc).__name__}, after {attempt} attempts"
                    ) from exc
                problem, wait = type(exc).__name__, policy.backoff_s * 2 ** (attempt - 1)
            else:
                if response.status not in RETRY_STATUSES or attempt == policy.max_attempts:
                    return response
                problem = f"HTTP {response.status}"
                asked = self._retry_after(response.headers.get("retry-after"))
                wait = policy.backoff_s * 2 ** (attempt - 1) if asked is None else asked
            wait = min(wait, policy.max_wait_s)
            logger.info("fetch.retrying", url=url, attempt=attempt, problem=problem, wait_s=wait)
            self._sleep(wait)
        raise AssertionError("unreachable")  # pragma: no cover

    def _wait_turn(self, site: _Site) -> None:
        now = self._clock()
        start = max(now, site.next_request_at)
        if start > now:
            self._sleep(start - now)
        site.next_request_at = start + site.interval_s

    def _send(self, url: str) -> _Response:
        self.requests += 1
        with self._client.stream("GET", url) as response:
            body = bytearray()
            for chunk in response.iter_bytes():
                body.extend(chunk)
                if len(body) > self.policy.max_bytes:
                    raise FetchFailedError(url, f"larger than {self.policy.max_bytes:,} bytes")
            return _Response(str(response.url), response.status_code, response.headers, bytes(body))

    def _retry_after(self, value: str | None) -> float | None:
        if value is None:
            return None
        if value.strip().isdigit():
            return float(value)
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
        return max(0.0, (when - self._now()).total_seconds())
