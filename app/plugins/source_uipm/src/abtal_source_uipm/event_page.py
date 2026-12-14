"""An event page: one results table per gender and round, read into staged results for Egyptians.

A table's header names its disciplines (``<th colspan="3">Fencing</th>``) and its first body row
names each discipline's columns ("pts", "pos", "wins", "time"). Columns are found by those names,
not by position, so a table with another discipline order still reads correctly.
"""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from itertools import takewhile
from typing import Final
from urllib.parse import urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from abtal.sports.contracts import (
    AthleteIn,
    CompetitionLevel,
    EventIn,
    EventRound,
    JsonObject,
    RawDocument,
    StagedResultIn,
)

EGYPT: Final = "eg"  # the flag's ISO 3166-1 alpha-2 code: flag-iso2-h15-eg
DISCIPLINES: Final[Mapping[str, str]] = {
    "fencing": "fencing",
    "obstacle": "obstacle",
    "swimming": "swimming",
    "riding": "riding",
    "laser run": "laser_run",
}
# Result schema version by the format's disciplines (the pentathlon plug-in's FORMATS).
FORMATS: Final[Mapping[frozenset[str], int]] = {
    frozenset({"fencing", "obstacle", "swimming", "laser_run"}): 3,
    frozenset({"fencing", "riding", "swimming", "laser_run"}): 2,
}
ELIMINATED: Final = "EL"
STATUSES: Final = {"DNF": "dnf", "DNS": "dns", "DSQ": "dsq", "DQ": "dsq", "EL": "eliminated"}
CONTINENTAL: Final = re.compile(
    r"\b(?:asian|african|european|oceania|pan ?american|panamerican|south american|norceca|"
    r"ampc|confederation)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Event:
    slug: str  # "uipm-2026-pentathlon-world-cup-1"
    title: str
    city: str | None
    country: str | None  # "EGY", as UIPM writes it
    first_day: date

    @property
    def name_en(self) -> str:
        if self.city and self.city.lower() not in self.title.lower():
            return f"{self.title}, {self.city}"
        return self.title

    @property
    def level(self) -> CompetitionLevel:
        if re.search(r"\b(?:world|olympic)", self.title, re.IGNORECASE):
            return CompetitionLevel.WORLD
        if CONTINENTAL.search(self.title):
            return CompetitionLevel.CONTINENTAL
        return CompetitionLevel.NATIONAL


@dataclass(frozen=True)
class Column:
    # "pos", "name", "nation", "total", a discipline key or "other". HCP is "other": it is the gap
    # to the winner in points, not the laser run's start delay, so it isn't kept.
    group: str
    label: str  # the sub-column: "pts", "pos", "wins", "time", "" for single columns


@dataclass(frozen=True)
class Table:
    """One results table and what its tab and the event say about every row in it."""

    event: Event
    category: str
    session: str
    round: EventRound
    columns: list[Column]
    schema_version: int


def results(doc: RawDocument, *, source_key: str) -> Iterator[StagedResultIn]:
    tree = LexborHTMLParser(doc.body.decode("utf-8", errors="replace"))
    event = _event(tree, doc.url)
    if event is None:
        return
    for wrapper in tree.css("div.table-wrapper[data-id]"):
        tab = wrapper.attributes.get("data-id") or ""
        table = wrapper.css_first("table")
        if table is None or "|" not in tab:
            continue
        group, session = (part.strip() for part in tab.split("|", 1))
        category = category_of(group, event.title)
        round_ = round_of(session)
        columns = _columns(table)
        version = FORMATS.get(
            frozenset(c.group for c in columns if c.group in DISCIPLINES.values())
        )
        if category is None or round_ is None or version is None:
            continue
        context = Table(event, category, session, round_, columns, version)
        for row in table.css("tbody tr"):
            item = _result(row, context, doc, source_key)
            if item is not None:
                yield item


def _event(tree: LexborHTMLParser, url: str) -> Event | None:
    title = tree.css_first("article.uipm-highlighted-event h1")
    day = tree.css_first("article.uipm-highlighted-event time[datetime]")
    if title is None or day is None:
        return None
    city = tree.css_first("article.uipm-highlighted-event .field--name-field-city .field__item")
    country = tree.css_first(
        "article.uipm-highlighted-event .field--name-field-location .field__item"
    )
    return Event(
        slug=urlsplit(url).path.rstrip("/").rsplit("/", 1)[1],
        title=title.text(strip=True),
        city=city.text(strip=True) if city else None,
        country=country.text(strip=True) if country else None,
        first_day=date.fromisoformat((day.attributes.get("datetime") or "")[:10]),
    )


def category_of(group: str, title: str) -> str | None:
    """The pentathlon category of a tab ("Men", "Junior Women") at an event titled ``title``;
    None when it isn't one the sport has, or the age group can't be told."""
    words = group.lower()
    if "relay" in words or "mixed" in words:
        return None  # team entries: not built yet
    gender = "women" if "women" in words else "men" if re.search(r"\bmen\b", words) else None
    if gender is None:
        return None
    age = _age(group) or _age_of_title(title)
    return f"{age}_{gender}" if age else None


def _age(text: str) -> str | None:
    """The single age group ``text`` names: senior, junior, youth (U19); None for none or several,
    and "other" for one the sport has no category for."""
    found = set()
    if re.search(r"\bseniors?\b", text, re.IGNORECASE):
        found.add("senior")
    if re.search(r"\bjuniors?\b", text, re.IGNORECASE):
        found.add("junior")
    if re.search(r"\b(?:U19|youth)\b", text, re.IGNORECASE):
        found.add("youth")
    if re.search(r"\b(?:U1[1357]|masters)\b", text, re.IGNORECASE):
        found.add("other")
    return found.pop() if len(found) == 1 and "other" not in found else None


def _age_of_title(title: str) -> str | None:
    if not re.search(r"\b(?:seniors?|juniors?|U\d\d|youth|masters)\b", title, re.IGNORECASE):
        return "senior"  # a World Cup, a championship: the senior event
    return _age(title)


def round_of(session: str) -> EventRound | None:
    name = session.lower()
    if name.startswith("final"):
        return EventRound.FINAL
    if name.startswith("semi"):
        return EventRound.SEMI
    if name.startswith(("qualification", "heat")):
        return EventRound.HEAT
    return None


def _columns(table: LexborNode) -> list[Column]:
    groups: list[str] = []
    for th in table.css("thead th"):
        name = th.text(strip=True).lower()
        span = int(th.attributes.get("colspan") or 1)
        if name in DISCIPLINES:
            groups += [DISCIPLINES[name]] * span
        elif name in {"pos", "name", "nation", "total"}:
            groups += [name] * span
        else:
            groups += ["other"] * span
    first = table.css_first("tbody tr")
    labels: list[str] = []
    if first is not None:
        for td in first.css("td"):
            span = int(td.attributes.get("colspan") or 1)
            labels += [td.text(strip=True).lower()] * span
    labels += [""] * (len(groups) - len(labels))
    return [Column(group, label) for group, label in zip(groups, labels, strict=False)]


def _result(
    row: LexborNode, table: Table, doc: RawDocument, source_key: str
) -> StagedResultIn | None:
    cells = row.css("td")
    columns, event = table.columns, table.event
    if len(cells) != len(columns):
        return None  # the sub-header row, or a row of another shape
    by_column = list(zip(columns, cells, strict=True))
    nation = next((cell for column, cell in by_column if column.group == "nation"), None)
    flag = nation.css_first(".flag-icon") if nation is not None else None
    if flag is None or f"flag-iso2-h15-{EGYPT}" not in (flag.attributes.get("class") or ""):
        return None
    name_cell = next(cell for column, cell in by_column if column.group == "name")
    link = name_cell.css_first("a[href^='/athlete/']")
    athlete_slug = (link.attributes.get("href") or "").rsplit("/", 1)[1] if link else None
    written = name_cell.text(strip=True)
    values = {(column.group, column.label): cell.text(strip=True) for column, cell in by_column}
    position = values.get(("pos", ""), "")
    rank = int(position) if position.isdigit() else None
    payload = _payload(values, columns, position)
    session_key = re.sub(r"[^a-z0-9]+", "-", table.session.lower()).strip("-")
    person = athlete_slug or re.sub(r"[^a-z0-9]+", "-", written.lower()).strip("-")
    return StagedResultIn(
        external_key=f"{source_key}:{event.slug}:{table.category}:{session_key}:{person}",
        source_url=doc.url,
        event=EventIn(
            competition_name_en=event.name_en,
            event_date=event.first_day,
            discipline="individual",
            category=table.category,
            city=event.city,
            country=event.country,
            competition_level=event.level,
            round=table.round,
        ),
        athlete=AthleteIn(
            name_en=display_name(written),
            nation="EGY",
            external_id=f"{source_key}:{athlete_slug}" if athlete_slug else None,
        ),
        rank=rank,
        payload=payload,
        schema_version=table.schema_version,
    )


def _payload(
    values: Mapping[tuple[str, str], str], columns: list[Column], position: str
) -> JsonObject:
    total = values.get(("total", ""), "")
    payload: JsonObject = {
        "status": "ok" if position.isdigit() else STATUSES.get(position.upper(), "dnf"),
        "total_points": int(total) if total.isdigit() else 0,
    }
    for discipline in dict.fromkeys(c.group for c in columns if c.group in DISCIPLINES.values()):
        points = values.get((discipline, "pts"), "")
        if points == ELIMINATED:
            payload[discipline] = {"points": 0, "status": "eliminated"}
            continue
        if not points.isdigit():
            continue
        part: JsonObject = {"points": int(points)}
        wins = values.get((discipline, "wins"), "")
        if discipline == "fencing" and wins.isdigit():
            part["victories"] = int(wins)
        time_ms = milliseconds(values.get((discipline, "time"), ""))
        if time_ms:
            part["time_ms"] = time_ms
        payload[discipline] = part
    return payload


def milliseconds(text: str) -> int | None:
    """ "10:29.93" (minutes, seconds) or "1:02:03.45" as whole milliseconds; None otherwise."""
    if not re.fullmatch(r"\d+(?::\d{1,2}){1,2}\.\d{1,3}", text):
        return None
    seconds = Decimal(0)
    for part in text.split(":"):
        seconds = seconds * 60 + Decimal(part)
    return int(seconds * 1000)


def display_name(written: str) -> str:
    """UIPM writes the family name first, in capitals: "EL ASHQAR Mohamed" is Mohamed El Ashqar."""
    words = written.split()
    family = list(takewhile(lambda word: word.isupper() and len(word) > 1, words))
    given = words[len(family) :]
    if not family or not given:
        return " ".join(_capitalized(word) for word in words)
    return " ".join([*given, *(_capitalized(word) for word in family)])


def _capitalized(word: str) -> str:
    return "-".join(part[:1].upper() + part[1:].lower() for part in word.split("-"))
