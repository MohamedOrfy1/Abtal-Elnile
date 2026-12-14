"""Bilingual athlete search (ADR-006): what goes into the index, and how names are made findable.

Fans type a name in Arabic or English, spelled their own way: محمد or Mohamed or Mohammed, El
Sherbini or Elsherbini or الشربيني or شربيني. Three things make those meet:

1. **One normal form** (``abtal.platform.names.normalize_name``), applied to every indexed name
   and to every query: Arabic letter variants folded, tashkeel and tatweel removed, Latin case
   and accents folded.
2. **Name variants**, indexed next to each name: the article joined or swapped ("el sherbini",
   "elsherbini", "al sherbini") and, in Arabic, dropped ("الشربيني", "شربيني").
3. **Transliteration synonyms**, given to Meilisearch: groups of spellings of the same name in
   Latin letters, and its Arabic form. Meilisearch's own typo tolerance covers the rest.

The index is a projection, rebuilt from Postgres at any time (``abtal reindex``); it never holds a
date of birth. Plain data and rules only.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final
from uuid import UUID

from abtal.platform.names import normalize_name

ATHLETES_INDEX: Final = "athletes"

# Each group is one name as people spell it: its Arabic form (normalized) and Latin spellings.
# Curated, not generated: a rule like "ou -> u" would also merge names that differ.
TRANSLITERATIONS: Final[tuple[tuple[str, ...], ...]] = (
    ("محمد", "mohamed", "mohammed", "muhammad", "mohammad", "mohamad", "mhmd"),
    ("احمد", "ahmed", "ahmad", "ahmd"),
    ("محمود", "mahmoud", "mahmud", "mahmood"),
    ("مصطفي", "mostafa", "moustafa", "mustafa", "mostapha", "mustapha"),
    ("عمر", "omar", "omer", "umar"),
    ("علي", "ali", "aly"),
    ("حسن", "hassan", "hasan"),
    ("حسين", "hussein", "hussain", "hossein", "husein"),
    ("ابراهيم", "ibrahim", "ebrahim"),
    ("يوسف", "youssef", "yousef", "yusuf", "youssif", "yousif"),
    ("خالد", "khaled", "khalid"),
    ("طارق", "tarek", "tariq", "tarik"),
    ("كريم", "karim", "kareem"),
    ("هشام", "hesham", "hisham"),
    ("عبد", "abd", "abdel", "abdul", "abdal"),
    ("نور", "nour", "noor", "nur"),
    ("نوران", "nouran", "nuran", "noran"),
    ("فريده", "farida", "fareeda", "faridah"),
    ("هانيا", "hania", "haniya", "hanya"),
    ("سلمي", "salma", "selma"),
    ("ياسمين", "yasmin", "yasmine", "jasmine"),
    ("رنا", "rana"),
    ("امينه", "amina", "ameena", "aminah"),
    ("فاطمه", "fatma", "fatima", "fatmah"),
    ("مريم", "mariam", "maryam", "miriam"),
    ("الشربيني", "elsherbini", "sherbini", "sherbiny", "elsherbiny"),
    ("فرج", "farag", "faraj"),
    ("عسل", "asal", "assal"),
)
ARTICLES_LATIN: Final = ("el", "al")
ARTICLE_ARABIC: Final = "ال"


def name_variants(name: str) -> list[str]:
    """The normalized name and the forms people also type: articles joined, swapped, dropped."""
    base = normalize_name(name)
    if not base:
        return []
    words = base.split()
    variants = [base]
    for i, word in enumerate(words[:-1]):
        if word in ARTICLES_LATIN:
            rest = words[i + 1]
            joined = [*words[:i], word + rest, *words[i + 2 :]]
            variants.append(" ".join(joined))
            for other in ARTICLES_LATIN:
                if other != word:
                    variants.append(" ".join([*words[:i], other, *words[i + 1 :]]))
                    variants.append(" ".join([*words[:i], other + rest, *words[i + 2 :]]))
            variants.append(" ".join([*words[:i], *words[i + 1 :]]))
    for i, word in enumerate(words):
        if word.startswith(ARTICLE_ARABIC) and len(word) > len(ARTICLE_ARABIC) + 1:
            variants.append(" ".join([*words[:i], word[len(ARTICLE_ARABIC) :], *words[i + 1 :]]))
    return list(dict.fromkeys(variants))  # keep order, drop repeats


def synonyms(groups: Iterable[tuple[str, ...]] = TRANSLITERATIONS) -> dict[str, list[str]]:
    """Meilisearch's synonym map: every spelling in a group finds the others (both ways)."""
    merged: dict[str, set[str]] = {}
    for group in groups:
        words = {normalize_name(w) for w in group if normalize_name(w)}
        for word in words:
            merged.setdefault(word, set()).update(words - {word})
    return {word: sorted(others) for word, others in sorted(merged.items()) if others}


def normalize_query(query: str) -> str:
    return normalize_name(query)


# ---------------------------------------------------------------- the indexed document


@dataclass(frozen=True)
class AthleteDocument:
    """One athlete as search sees them. Shown fields (names, slug, sports) and searched fields
    (``names``: every variant of every name and alias) are kept apart."""

    id: UUID
    slug: str
    name_ar: str | None
    name_en: str | None
    gender: str
    governorate: str | None
    sports: tuple[str, ...]
    club_ids: tuple[UUID, ...]
    names: tuple[str, ...]
    age_groups: tuple[str, ...] = ()  # of the categories with the athlete's published results

    def to_json(self) -> dict[str, object]:
        return {
            "id": str(self.id),
            "slug": self.slug,
            "name_ar": self.name_ar,
            "name_en": self.name_en,
            "gender": self.gender,
            "governorate": self.governorate,
            "sports": list(self.sports),
            "club_ids": [str(c) for c in self.club_ids],
            "names": list(self.names),
            "age_groups": list(self.age_groups),
        }


def athlete_document(
    *,
    athlete_id: UUID,
    slug: str,
    name_ar: str | None,
    name_en: str | None,
    gender: str,
    governorate: str | None,
    sports: Iterable[str],
    club_ids: Iterable[UUID],
    aliases: Iterable[str],
    age_groups: Iterable[str] = (),
) -> AthleteDocument:
    every = [n for n in (name_ar, name_en, *aliases) if n]
    names = list(dict.fromkeys(v for name in every for v in name_variants(name)))
    return AthleteDocument(
        id=athlete_id,
        slug=slug,
        name_ar=name_ar,
        name_en=name_en,
        gender=gender,
        governorate=governorate,
        sports=tuple(sorted(set(sports))),
        club_ids=tuple(sorted(set(club_ids), key=str)),
        names=tuple(names),
        age_groups=tuple(sorted(set(age_groups))),
    )


INDEX_SETTINGS: Final[Mapping[str, object]] = {
    "searchableAttributes": ["names"],
    "displayedAttributes": ["id", "slug", "name_ar", "name_en", "gender", "sports", "club_ids"],
    "filterableAttributes": ["sports", "gender", "governorate", "club_ids", "age_groups"],
    "rankingRules": ["words", "typo", "proximity", "attribute", "exactness"],
    "typoTolerance": {"minWordSizeForTypos": {"oneTypo": 4, "twoTypos": 8}},
}


def index_settings() -> dict[str, object]:
    return {**INDEX_SETTINGS, "synonyms": synonyms()}


def filter_expression(
    *,
    sport: str | None,
    gender: str | None,
    governorate: str | None,
    club_id: UUID | None,
    age_group: str | None = None,
) -> list[str]:
    """Meilisearch filters, each value quoted: the keys come from users."""
    found = []
    for field, value in (
        ("sports", sport),
        ("gender", gender),
        ("governorate", governorate),
        ("club_ids", str(club_id) if club_id else None),
        ("age_groups", age_group),
    ):
        if value:
            escaped = value.replace("\\", "\\\\").replace('"', '\\"')
            found.append(f'{field} = "{escaped}"')
    return found
