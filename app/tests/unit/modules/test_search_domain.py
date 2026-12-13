"""How names become findable (ADR-006): variants, transliteration synonyms, filters."""

from uuid import UUID

import pytest

from abtal.modules.search.domain import (
    TRANSLITERATIONS,
    athlete_document,
    filter_expression,
    name_variants,
    normalize_query,
    synonyms,
)
from abtal.modules.search.service import athletes_to_index

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        (
            "Nour El Sherbini",
            {
                "nour el sherbini",
                "nour elsherbini",
                "nour al sherbini",
                "nour alsherbini",
                "nour sherbini",
            },
        ),
        ("نور الشربيني", {"نور الشربيني", "نور شربيني"}),
        ("Mostafa Asal", {"mostafa asal"}),
        ("مُصْطَفَى عَسَل", {"مصطفي عسل"}),
        ("أحمد", {"احمد"}),
        ("", set()),
    ],
)
def test_name_variants(name: str, expected: set[str]) -> None:
    assert set(name_variants(name)) == expected


def test_a_lone_article_is_not_a_variant_of_nothing() -> None:
    assert name_variants("Ali El") == ["ali el"]
    assert name_variants("ال") == ["ال"]


def test_synonyms_go_both_ways_and_cross_scripts() -> None:
    found = synonyms()

    assert "mohammed" in found["mohamed"]
    assert "mohamed" in found["mohammed"]
    assert "mohamed" in found["محمد"]
    assert "محمد" in found["mohamed"]
    assert "مصطفي" in found["mostafa"]  # ى folded to ي, as queries are
    for word, others in found.items():
        assert word not in others
        assert all(word in found[other] for other in others)


def test_every_transliteration_is_already_in_normal_form() -> None:
    for group in TRANSLITERATIONS:
        assert len(group) >= 2
        assert all(normalize_query(word) for word in group)


def test_a_query_is_normalized_like_the_index() -> None:
    assert normalize_query("  NOUR  El-Sherbini ") == "nour el sherbini"
    assert normalize_query("نُور الشّربيني") == "نور الشربيني"


def test_filters_quote_what_users_send() -> None:
    assert filter_expression(sport="squash", gender="f", governorate=None, club_id=None) == [
        'sports = "squash"',
        'gender = "f"',
    ]
    assert filter_expression(
        sport='x" OR gender = "m', gender=None, governorate=None, club_id=UUID(int=1)
    ) == [
        'sports = "x\\" OR gender = \\"m"',
        f'club_ids = "{UUID(int=1)}"',
    ]


def test_the_document_searches_every_name_and_never_holds_a_birth_date() -> None:
    document = athlete_document(
        athlete_id=UUID(int=1),
        slug="nour-el-sherbini",
        name_ar="نور الشربيني",
        name_en="Nour El Sherbini",
        gender="f",
        governorate="alexandria",
        sports=["squash", "squash"],
        club_ids=[],
        aliases=["Nour Elsherbini"],
    ).to_json()

    assert document["sports"] == ["squash"]
    assert "nour sherbini" in document["names"]  # type: ignore[operator]
    assert "نور شربيني" in document["names"]  # type: ignore[operator]
    assert not any("birth" in key for key in document)


def test_the_athletes_an_event_names() -> None:
    one, two = UUID(int=1), UUID(int=2)

    assert athletes_to_index({"athlete_id": str(one), "changed_fields": []}) == [one]
    assert athletes_to_index({"athlete_ids": [str(one), str(two), str(one)]}) == [one, two]
    assert athletes_to_index({"from_athlete_id": str(two), "into_athlete_id": str(one)}) == [
        two,
        one,
    ]
    assert athletes_to_index({"competition_id": str(one)}) == []
