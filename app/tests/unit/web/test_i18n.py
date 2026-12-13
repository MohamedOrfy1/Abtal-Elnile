"""The console speaks Arabic and English: every message in both, every key a template uses
exists, and every status the domain can be in has a label."""

import re
from datetime import date
from pathlib import Path

import pytest

from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.web import routes
from abtal.web.i18n import MESSAGES, SPORTS, Translator, parse_lang

pytestmark = pytest.mark.unit

TEMPLATES = Path(routes.__file__).parent / "templates"
AR, EN = Translator("ar"), Translator("en")


def test_every_message_has_both_languages() -> None:
    for key, (ar, en) in MESSAGES.items():
        assert ar.strip(), key
        assert en.strip(), key
        assert re.findall(r"{(\w+)}", ar) == re.findall(r"{(\w+)}", en), key


def test_every_key_a_template_uses_exists() -> None:
    used = set()
    for template in TEMPLATES.rglob("*.html"):
        # Literal keys only: t("queue.title"). Built keys, t("review." ~ status), are checked
        # by test_every_state_has_a_label.
        used |= set(re.findall(r"""\bt\(\s*["']([\w.-]+)["']\s*[,)]""", template.read_text()))
    assert used, "no translated text found: has the template syntax changed?"
    assert sorted(used - set(MESSAGES)) == []


@pytest.mark.parametrize(
    ("prefix", "values"),
    [
        ("review", [s.value for s in curation.ReviewStatus]),
        ("match", [s.value for s in curation.MatchStatus]),
        ("batch", [s.value for s in curation.BatchStatus]),
        ("level", [level.value for level in competitions.CompetitionLevel]),
        ("round", [r.value for r in competitions.Round]),
        ("error", sorted({key for _kind, _status, key in routes._ERRORS})),
        ("done", ["matched", "verified", "rejected", "published"]),
    ],
)
def test_every_state_has_a_label(prefix: str, values: list[str]) -> None:
    assert [v for v in values if f"{prefix}.{v}" not in MESSAGES] == []


def test_direction_and_the_other_language() -> None:
    assert (AR.dir, AR.other, EN.dir, EN.other) == ("rtl", "en", "ltr", "ar")


def test_unknown_languages_fall_back_to_arabic() -> None:
    assert [parse_lang(v) for v in ("en", "ar", "fr", None, "")] == ["en", "ar", "ar", "ar", "ar"]


def test_values_fill_in() -> None:
    assert EN("queue.published", published=3, failed=1) == "3 published, 1 not."
    assert AR("queue.published", published=3, failed=1) == "نُشرت 3، ولم تُنشر 1."


def test_dates_in_each_language_with_western_digits() -> None:
    assert AR.date(date(2026, 10, 14)) == "14 أكتوبر 2026"
    assert EN.date(date(2026, 10, 14)) == "14 October 2026"
    assert AR.date(None) == ""


def test_names_prefer_the_page_language_then_the_other() -> None:
    assert AR.pick("نور الشربيني", "Nour El Sherbini") == "نور الشربيني"
    assert EN.pick("نور الشربيني", "Nour El Sherbini") == "Nour El Sherbini"
    assert EN.pick("نور الشربيني", None) == "نور الشربيني"
    assert AR.pick(None, None) == ""


def test_sport_names() -> None:
    assert AR.sport("squash") == SPORTS["squash"][0]
    assert EN.sport("swimming") == "Swimming"
    assert EN.sport("curling") == "curling"
