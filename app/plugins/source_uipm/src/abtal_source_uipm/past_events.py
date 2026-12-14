"""The past-events list: which event pages to read, and the list's next page."""

import re
from collections.abc import Iterator
from typing import Final
from urllib.parse import urljoin

from selectolax.lexbor import LexborHTMLParser

from abtal.sports.contracts import FetchTask, RawDocument

# Age groups the pentathlon plug-in has no category for. An event for those only isn't read.
_TOO_YOUNG: Final = re.compile(r"\bU1[1357]\b", re.IGNORECASE)
_OURS: Final = re.compile(r"\b(?:senior|junior|U19|youth)", re.IGNORECASE)


def worth_reading(title: str) -> bool:
    """Whether an event may hold results the platform can stage: not one for U17 and younger
    only, not masters, not para-pentathlon (filtered by its badge, but also by its title)."""
    if re.search(r"\b(?:masters|para)\b", title, re.IGNORECASE):
        return False
    return not (_TOO_YOUNG.search(title) and not _OURS.search(title))


def links(doc: RawDocument) -> Iterator[FetchTask]:
    """Every pentathlon event on the page worth reading, then the next page, if any."""
    tree = LexborHTMLParser(doc.body.decode("utf-8", errors="replace"))
    for item in tree.css("article.uipm-event-list"):
        anchor = item.css_first("h2 a")
        badge = item.css_first(".field--name-field-subsport span")
        if anchor is None or badge is None:
            continue
        href = anchor.attributes.get("href") or ""
        if badge.attributes.get("class") != "pentathlon" or not href.startswith("/event/"):
            continue  # para-pentathlon, laser run, obstacle...: other sports
        if worth_reading(anchor.text(strip=True)):
            yield FetchTask(urljoin(doc.url, href), "event", external_id=href.rsplit("/", 1)[1])
    following = tree.css_first("li.pager__item--next a")
    next_page = following.attributes.get("href") if following is not None else None
    if next_page:
        yield FetchTask(urljoin(doc.url, next_page), "past-events")
