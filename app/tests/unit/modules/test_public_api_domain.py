"""The public API's own rules: who shows a birth year, and which language names come in."""

from datetime import date

import pytest

from abtal.modules.public_api.domain import age_on, display, pick_lang, public_birth_year

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("born", "on", "age"),
    [
        (date(2008, 6, 1), date(2026, 5, 31), 17),
        (date(2008, 6, 1), date(2026, 6, 1), 18),
        (date(2008, 2, 29), date(2026, 2, 28), 17),
        (date(2008, 2, 29), date(2026, 3, 1), 18),
    ],
)
def test_age_counts_whole_years(born: date, on: date, age: int) -> None:
    assert age_on(born, on) == age


def test_only_adults_show_a_birth_year() -> None:
    assert public_birth_year(date(2008, 6, 1), date(2026, 5, 31)) is None  # 17: nothing
    assert public_birth_year(date(2008, 6, 1), date(2026, 6, 1)) == 2008  # 18 today
    assert public_birth_year(None, date(2026, 6, 1)) is None


@pytest.mark.parametrize(
    ("query", "header", "lang"),
    [
        ("ar", "en-GB", "ar"),
        ("en", "ar", "en"),
        (None, "ar-EG,ar;q=0.9,en;q=0.8", "ar"),
        (None, "fr-FR, en;q=0.5", "en"),
        (None, "fr", "en"),
        (None, None, "en"),
        ("de", None, "en"),
    ],
)
def test_language_from_the_query_then_the_header(
    query: str | None, header: str | None, lang: str
) -> None:
    assert pick_lang(query, header) == lang


def test_display_name_falls_back_to_the_other_language() -> None:
    assert display("نور", "Nour", "ar") == "نور"
    assert display("نور", "Nour", "en") == "Nour"
    assert display(None, "Nour", "ar") == "Nour"
    assert display(None, None, "en") == ""
