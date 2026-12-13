"""Squash results from Wikipedia's PSA season pages: the first source plug-in (ADR-007).

Wikipedia writes up each PSA tour season on one page, such as "2025–26 PSA Squash Tour": a
calendar table per month, one row per draw, naming the champion, runner-up, semi-finalists and
quarter-finalists, each with a flag for their nation. Those columns are a squash result's
``placement_round`` (W, F, SF, QF), so every Egyptian player in them becomes a staged result. Each
draw's tier ("Men: Challenger 15", "Women: World Events – Platinum") becomes the result's ``tier``
(squash result schema v2), so a Challenger isn't ranked like a Platinum.

Why Wikipedia: SquashInfo, World Aquatics and PSA forbid automated access in their terms (PRD,
"Sources checked"). Wikipedia's content is CC BY-SA 4.0, and its robots.txt allows article pages,
so the plug-in asks for ``/wiki/`` pages only and links each result to the revision it was read
from, which is both its provenance and its attribution.

Limits: the pages list the quarter-finals onward only, so earlier rounds never appear; seasons
before 2022–23 aren't planned, because their pages haven't been checked against this parser;
and Wikipedia can be wrong, which is why a curator checks every row before it is published.
"""

from collections.abc import Iterable, Iterator
from datetime import date
from urllib.parse import quote

from abtal.sports.contracts import (
    FetchTask,
    PoliteClient,
    RateLimit,
    RawDocument,
    StagedMatchIn,
    StagedResultIn,
)
from abtal_source_wikipedia_squash import season_page

__all__ = ["WikipediaSquashSource", "plugin", "season_title", "season_url"]

ARTICLES = "https://en.wikipedia.org/wiki/"
FIRST_SEASON = 2022  # 2022–23, the oldest season page checked against the parser
SEASON_STARTS_IN = 8  # August: a season runs from August to July


def season_of(day: date) -> int:
    """The year the PSA season holding ``day`` started in: 2025 for "2025–26"."""
    return day.year if day.month >= SEASON_STARTS_IN else day.year - 1


def season_title(start: int) -> str:
    """The page's title. The PSA World Tour became the PSA Squash Tour in 2024–25."""
    tour = "PSA Squash Tour" if start >= 2024 else "PSA World Tour"  # noqa: PLR2004
    return f"{start}–{(start + 1) % 100:02d} {tour}"


def season_url(start: int) -> str:
    return ARTICLES + quote(season_title(start).replace(" ", "_"))


class WikipediaSquashSource:
    key = "wikipedia_squash"
    sport_key = "squash"
    contract_version = 1
    rate_limit = RateLimit(requests=1, per_seconds=5.0)  # a run reads one page per season

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        first = max(season_of(since), FIRST_SEASON)
        return [
            FetchTask(season_url(start), "season-calendar", external_id=f"{start}-{start + 1}")
            for start in range(first, season_of(until) + 1)
        ]

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        return http.get(task.url)

    def parse(self, doc: RawDocument) -> Iterator[StagedResultIn | StagedMatchIn]:
        yield from season_page.results(doc, source_key=self.key)


plugin = WikipediaSquashSource()
