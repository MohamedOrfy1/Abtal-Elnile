"""The Arabic and Latin name normalizer (ADR-006) and slugs."""

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from abtal.platform.names import normalize_name, slugify

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("variants", "normalized"),
    [
        (["أحمد", "احمد", "إحمد", "آحمد"], "احمد"),  # alef with hamza or madda
        (["فاطمة", "فاطمه"], "فاطمه"),  # taa marbuta
        (["مصطفى", "مصطفي"], "مصطفي"),  # alef maqsura
        (["مُحَمَّد", "محمد", "مـحـمـد"], "محمد"),  # tashkeel and tatweel
        (["Hélène Saïd", "helene said", "HELENE  SAID"], "helene said"),
        (["Abdel-Rahman", "abdel rahman", " Abdel_Rahman "], "abdel rahman"),
        (["عبد الرحمن", "عبد  الرحمن"], "عبد الرحمن"),
    ],
)
def test_spelling_variants_normalize_to_the_same_form(variants: list[str], normalized: str) -> None:
    assert {normalize_name(variant) for variant in variants} == {normalized}


def test_different_names_stay_different() -> None:
    assert normalize_name("نور") != normalize_name("نورا")
    assert normalize_name("Nour") != normalize_name("Noura")


@given(st.text(alphabet=st.characters(categories=["L", "M", "N", "P", "Z"]), max_size=40))
@example("ﶠ")  # a ligature: decomposed into تجى, whose ى must still fold to ي
@example("\N{BLACK-LETTER CAPITAL H}")  # a compatibility capital: decomposed, then folded
def test_normalizing_twice_changes_nothing(name: str) -> None:
    once = normalize_name(name)
    assert normalize_name(once) == once


@given(st.text(max_size=40))
def test_normalized_names_have_no_outer_or_double_spaces(name: str) -> None:
    normalized = normalize_name(name)
    assert normalized == normalized.strip()
    assert "  " not in normalized


@pytest.mark.parametrize(
    ("text", "slug"),
    [
        ("Mariam Adel", "mariam-adel"),
        ("  Ziad  El-Sissy ", "ziad-el-sissy"),
        ("Hélène O'Brien", "helene-o-brien"),
        ("محمد", ""),  # Arabic has no Latin slug; callers fall back to an ID
    ],
)
def test_slugify(text: str, slug: str) -> None:
    assert slugify(text) == slug
