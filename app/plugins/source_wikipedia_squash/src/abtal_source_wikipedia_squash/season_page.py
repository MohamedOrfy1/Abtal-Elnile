"""Reading a PSA season page: its monthly calendar tables, row by row, into staged results.

A calendar table looks like this (one row per draw; a tournament with a men's and a women's draw
spans two rows, its name and dates written once with ``rowspan="2"``)::

    Tournament                     | Date         | Champion            | Runner-Up | SF | QF
    Milwaukee Hong Kong Open       | 1–7 December | (flag) Mostafa Asal | (flag) ...
      Hong Kong, China             |              |   11–6, 11–8, 11–6  |
      Men: World Events – Platinum |              |   (25th PSA title)  |
      Women: World Events – ...    |              | (flag) Nour El Sherbini ...  (the second row)

Each player is a flag (their nation) followed by their name, usually a link to their article. The
link's title becomes the athlete's ID (``enwiki:Mostafa_Asal``), so the next run matches them
straight away once a curator has confirmed who they are.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from typing import Final
from urllib.parse import quote, unquote, urlsplit

from selectolax.lexbor import LexborHTMLParser, LexborNode

from abtal.sports.contracts import (
    AthleteIn,
    CompetitionLevel,
    EventIn,
    EventRound,
    RawDocument,
    StagedResultIn,
)

HEADER: Final = ("tournament", "date", "champion", "runner-up", "semifinalists", "quarterfinalists")
# Placement columns: the squash placement_round, and the placing it shares (two semi-finalists
# are both third, four quarter-finalists all fifth).
PLACEMENTS: Final = (("W", 1), ("F", 2), ("SF", 3), ("QF", 5))
CATEGORIES: Final = {"men": "senior_men", "women": "senior_women"}
MONTHS: Final = {
    name: number
    for number, name in enumerate(
        ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1
    )
}
SEASON_STARTS_IN: Final = 8  # August
PERMALINKS: Final = "https://en.wikipedia.org/w/index.php"

_TITLE = re.compile(r"^(\d{4})–\d{2}_PSA_")
_REVISION = re.compile(r'"wgRevisionId":(\d+)')
_REVISION_LINK = re.compile(r'about="[^"]*/revision/(\d+)"')  # Parsoid's page-level attribute
_DAY_MONTH = re.compile(r"(\d{1,2})\s+([A-Za-z]{3,})\.?(?:\s+(\d{4}))?")
_DRAW_LINE = re.compile(r"^(men|women)\s*:\s*(.*)$", re.IGNORECASE)  # "Men: Challenger 15"
_NAMED_DRAW = re.compile(r"^(men|women)['’]s\b", re.IGNORECASE)  # "Women's Paraguay Open"
_CHALLENGER = re.compile(r"\bchallenger(?:\s+tour)?\s*(\d{1,2})\b", re.IGNORECASE)
# Named tiers, most specific first. The labels changed over the seasons: "World Tour Platinum"
# (2022-24), "World Events – Diamond" (from 2024-25), "World Tour Finals" then "PSA Squash Tour
# Finals" (2025-26), "WSF & PSA Satellite".
_NAMED_TIERS: Final = (
    ("tour finals", "world_tour_finals"),
    ("world championship", "world_championship"),
    ("diamond", "diamond"),
    ("platinum", "platinum"),
    ("gold", "gold"),
    ("silver", "silver"),
    ("bronze", "bronze"),
    ("copper", "copper"),
    ("satellite", "satellite"),
)


class NotASeasonPageError(ValueError):
    """The page isn't a PSA season page this parser knows: its title or its layout changed."""


@dataclass(frozen=True)
class _Cell:
    node: LexborNode
    offset: int  # 0 on the row the cell is written in; 1, 2... on the rows its rowspan covers


@dataclass
class _Player:
    egyptian: bool
    name: str | None = None
    article: str | None = None  # "Mostafa_Asal"; None for a red link or plain text


def results(doc: RawDocument, *, source_key: str) -> Iterator[StagedResultIn]:
    title = unquote(urlsplit(doc.url).path.rsplit("/", 1)[-1])
    found = _TITLE.match(title)
    if found is None:
        raise NotASeasonPageError(f"{doc.url} is not a PSA season page")
    season_start = int(found.group(1))
    html = doc.body.decode("utf-8", errors="replace")
    source_url = _permalink(title, html) or doc.url
    tables = [t for t in LexborHTMLParser(html).css("table") if _is_calendar(t)]
    if not tables:
        raise NotASeasonPageError(f"{doc.url} has no calendar table: has the page layout changed?")
    for table in tables:
        for row in _rows(table):
            yield from _draw(row, season_start, source_key, source_url)


def _draw(
    row: list[_Cell], season_start: int, source_key: str, source_url: str
) -> Iterator[StagedResultIn]:
    tournament, when, *placements = row
    category = _category(tournament)
    end = _end_date(when.node, season_start)
    name, ref, city, country = _tournament(tournament.node)
    if category is None or end is None or name is None:
        return  # an empty or unusual row: nothing a curator could check
    labelled = category
    category = _named_category(name) or category
    tier = _tiers(tournament.node).get(labelled)
    payload_extra = {"tier": tier} if tier else {}
    event = EventIn(
        competition_name_en=name,
        event_date=end,
        discipline="singles",
        category=category,
        city=city,
        country=country,
        competition_level=CompetitionLevel.WORLD,  # every PSA tour event is international
        round=EventRound.DRAW,
    )
    for cell, (placement, rank) in zip(placements, PLACEMENTS, strict=True):
        for player in _players(cell.node):
            if not player.egyptian or player.name is None:
                continue
            athlete_ref = player.article or player.name.replace(" ", "_")
            yield StagedResultIn(
                external_key=f"{source_key}:{end.isoformat()}:{ref}:{category}:{athlete_ref}",
                source_url=source_url,
                event=event,
                athlete=AthleteIn(
                    name_en=player.name,
                    nation="EGY",
                    external_id=f"enwiki:{player.article}" if player.article else None,
                ),
                rank=rank,
                payload={"placement_round": placement, **payload_extra},
                schema_version=2,
            )


# ---------------------------------------------------------------- the table


def _is_calendar(table: LexborNode) -> bool:
    first = table.css_first("tr")
    if first is None:
        return False
    heads = tuple(_text(cell).lower() for cell in first.css("th"))
    return heads == HEADER


def _rows(table: LexborNode) -> Iterator[list[_Cell]]:
    """Every row with all six columns, a cell spanning rows repeated on each row it covers."""
    spanning: dict[int, tuple[_Cell, int]] = {}  # column: (cell, rows still to cover)
    for tr in table.css("tr"):
        written = [c for c in _children(tr) if c.tag in {"td", "th"}]
        if any(c.tag == "th" for c in written):
            continue  # a header row
        row: list[_Cell] = []
        column = 0
        while written or column in spanning:
            if column in spanning:
                cell, left = spanning.pop(column)
                row.append(_Cell(cell.node, cell.offset + 1))
                if left > 1:
                    spanning[column] = (_Cell(cell.node, cell.offset + 1), left - 1)
            else:
                node = written.pop(0)
                row.append(_Cell(node, 0))
                span = _int(node.attributes.get("rowspan"))
                if span > 1:
                    spanning[column] = (_Cell(node, 0), span - 1)
            column += 1
        if len(row) == len(HEADER):
            yield row


def _children(node: LexborNode) -> Iterator[LexborNode]:
    child = node.child
    while child is not None:
        yield child
        child = child.next


def _int(value: str | None) -> int:
    return int(value) if value and value.strip().isdigit() else 1


# ---------------------------------------------------------------- the tournament and its dates


def _category(tournament: _Cell) -> str | None:
    """Men's or women's draw: the tournament cell names its draws in row order ("Men: ...")."""
    labels = [
        CATEGORIES[label]
        for b in tournament.node.css("i b, b i")
        if (label := _text(b).lower()) in CATEGORIES
    ]
    return labels[tournament.offset] if tournament.offset < len(labels) else None


def _named_category(name: str) -> str | None:
    """The draw a tournament's own name gives, when it starts "Men's" or "Women's".

    It wins over the draw label: editors copy rows, and the page has held a "Men's Mozart Open"
    labelled "Women: Challenger 6" and a "Women's Paraguay Open" labelled "Men: Challenger 5".
    """
    found = _NAMED_DRAW.match(name)
    return CATEGORIES[found.group(1).lower()] if found else None


def _tiers(cell: LexborNode) -> dict[str, str]:
    """Each draw's PSA tier, by category: "Men: World Events – Platinum" is senior_men's platinum.

    A tier this parser doesn't recognise is left out, not guessed: the curator sees no tier, and
    the ranking weighs the result by its competition level instead.
    """
    tiers: dict[str, str] = {}
    for line in _lines(cell):
        found = _DRAW_LINE.match(line)
        if found is None:
            continue
        tier = tier_of(found.group(2))
        if tier is not None:
            tiers.setdefault(CATEGORIES[found.group(1).lower()], tier)
    return tiers


def tier_of(label: str) -> str | None:
    """``World Events – Platinum`` → ``platinum``; ``Challenger 15`` → ``challenger_15``."""
    challenger = _CHALLENGER.search(label)
    if challenger is not None:
        prize = int(challenger.group(1))
        return f"challenger_{prize}" if prize > 0 else None
    lowered = label.lower()
    return next((tier for words, tier in _NAMED_TIERS if words in lowered), None)


def _tournament(cell: LexborNode) -> tuple[str | None, str, str | None, str | None]:
    """Name, a reference for it (its article's title), city and country."""
    link = cell.css_first("b a")
    name = _text(link) if link is not None else None
    if not name:
        bold = cell.css_first("b")
        name = _text(bold) if bold is not None else None
    if not name:
        return None, "", None, None
    article = _article(link) if link is not None else None
    lines = _lines(cell)
    place = lines[1] if len(lines) > 1 else ""
    city, _, country = place.rpartition(", ")
    if not city:
        city, country = country, ""
    return name, article or name.replace(" ", "_"), city or None, country or None


def _end_date(cell: LexborNode, season_start: int) -> date | None:
    """The last day written ("1–7 December", "28 November – 4 December"), in the season's year:
    August to December in the first, January to July in the second."""
    found = _DAY_MONTH.findall(_text(cell))
    if not found:
        return None
    day, month_name, year = found[-1]
    month = MONTHS.get(month_name[:3].lower())
    if month is None:
        return None
    if not year:
        year = season_start if month >= SEASON_STARTS_IN else season_start + 1
    try:
        return date(int(year), month, int(day))
    except ValueError:
        return None


# ---------------------------------------------------------------- players


def _players(cell: LexborNode) -> list[_Player]:
    """Each flag starts a player; the name is the first link or text after it."""
    players: list[_Player] = []
    for node in _walk(cell):
        if _is_flag(node):
            players.append(_Player(egyptian=_is_egypt(node)))
            continue
        if not players or players[-1].name is not None:
            continue
        current = players[-1]
        if node.tag == "a":
            current.name = _text(node) or None
            current.article = _article(node)
        elif node.tag == "-text" and node.parent is not None and node.parent.tag != "a":
            current.name = " ".join((node.text_content or "").split()) or None
    return players


def _walk(node: LexborNode) -> Iterator[LexborNode]:
    """Descendants in document order, without looking inside flags."""
    for child in _children(node):
        yield child
        if not _is_flag(child):
            yield from _walk(child)


def _is_flag(node: LexborNode) -> bool:
    return node.tag == "span" and "flagicon" in (node.attributes.get("class") or "").split()


def _is_egypt(flag: LexborNode) -> bool:
    link, image = flag.css_first("a"), flag.css_first("img")
    return (
        (link is not None and link.attributes.get("title") == "Egypt")
        or (image is not None and image.attributes.get("alt") == "Egypt")
        or '"wt":"EGY"' in (flag.attributes.get("data-mw") or "")
    )


def _article(link: LexborNode) -> str | None:
    """The linked article's title, ``Mostafa_Asal``; None for a page that doesn't exist yet."""
    href = link.attributes.get("href") or ""
    if "new" in (link.attributes.get("class") or "").split() or "redlink=1" in href:
        return None
    path = urlsplit(href).path
    for prefix in ("/wiki/", "./"):
        if prefix in path:
            title = unquote(path.split(prefix, 1)[1]).replace(" ", "_")
            return title or None
    return None


# ---------------------------------------------------------------- text and links


def _text(node: LexborNode) -> str:
    return " ".join(node.text(deep=True).split())


def _lines(node: LexborNode) -> list[str]:
    """The cell's text, line by line (split at each ``<br>``), blank lines dropped."""
    lines: list[str] = []
    current: list[str] = []
    for child in _children(node):
        if child.tag == "br":
            lines.append(" ".join("".join(current).split()))
            current = []
        else:
            current.append(child.text(deep=True))
    lines.append(" ".join("".join(current).split()))
    return [line for line in lines if line]


def _permalink(title: str, html: str) -> str | None:
    """The link to the exact revision read: what a curator checks, and our attribution."""
    found = _REVISION.search(html) or _REVISION_LINK.search(html)
    if found is None:
        return None
    return f"{PERMALINKS}?title={quote(title)}&oldid={found.group(1)}"
