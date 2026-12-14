"""Modern pentathlon results from UIPM World Pentathlon's site: the second source plug-in (ADR-007).

UIPM lists past events at ``/past-events``, filtered by sport and date, ten to a page. Each
event's page holds its results: one table per gender and round ("Men | Qualifications A",
"Women | Final"), with each pentathlete's points, position and time in every discipline, their
nation and a link to their UIPM athlete page. So a run reads the list for its window, follows the
link to every pentathlon event on it (``parse`` yields those pages as ``FetchTask``s, and the next
list page too), and stages every Egyptian row of every round.

Checked at build step 15 (PRD, "Sources checked"): robots.txt allows these pages with a crawl
delay of 10 seconds, which the rate limit matches; the site has no terms of use or reuse notice.
Every result links to its UIPM event page. Dropped at once if UIPM objects.

Limits:
- UIPM's event page gives the first day only, so every result of an event is dated that day.
- A round's table is staged when its format is clear from its columns: the obstacle format
  (result schema v3, from 2025) or the laser-run format with riding (v2, 2009 to 2024). Older
  layouts are skipped.
- An age group is taken from the tab ("Junior Men") or, for plain "Men" and "Women" tabs, from an
  event title naming one age group only. Events for several age groups with plain tabs, relays,
  and age groups the sport has no category for (U17 and younger, masters) are skipped.
"""

from collections.abc import Iterable, Iterator
from datetime import date
from urllib.parse import urlencode, urlsplit

from abtal.sports.contracts import (
    FetchTask,
    PoliteClient,
    RateLimit,
    RawDocument,
    StagedMatchIn,
    StagedResultIn,
)
from abtal_source_uipm import event_page, past_events

__all__ = ["SITE", "UipmSource", "past_events_url", "plugin"]

SITE = "https://www.uipmworld.org"
FIRST_DAY = date(2025, 1, 1)  # the obstacle format's first season, and the layout checked
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def _uipm_date(day: date) -> str:
    """The list filter's date format, "08 Apr 2026" (English month names, whatever the locale)."""
    return f"{day.day:02d} {_MONTHS[day.month - 1]} {day.year}"


def past_events_url(since: date, until: date) -> str:
    query = urlencode(
        {
            "field_subsport": "Pentathlon",
            "field_start_end_date_value[date]": _uipm_date(since),
            "field_start_end_date_value2[date]": _uipm_date(until),
        }
    )
    return f"{SITE}/past-events?{query}"


class UipmSource:
    key = "uipm"
    sport_key = "pentathlon"
    contract_version = 1
    rate_limit = RateLimit(requests=1, per_seconds=10.0)  # robots.txt: Crawl-delay: 10

    def plan(self, since: date, until: date) -> Iterable[FetchTask]:
        since = max(since, FIRST_DAY)
        if since > until:
            return []
        return [FetchTask(past_events_url(since, until), "past-events")]

    def fetch(self, task: FetchTask, http: PoliteClient) -> RawDocument:
        return http.get(task.url)

    def parse(self, doc: RawDocument) -> Iterator[StagedResultIn | StagedMatchIn | FetchTask]:
        path = urlsplit(doc.url).path
        if path == "/past-events":
            yield from past_events.links(doc)
        elif path.startswith("/event/"):
            yield from event_page.results(doc, source_key=self.key)


plugin = UipmSource()
