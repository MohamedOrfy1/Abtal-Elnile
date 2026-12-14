"""The athletes domain: who an athlete is, the names they're known by, and where they belong.

Plain data and rules only: no database, no web framework (import-linter checks it).
"""

import re
from dataclasses import dataclass
from datetime import date
from enum import Enum, StrEnum
from uuid import UUID

from abtal.platform.names import slugify

# The 27 governorates of Egypt, as stable keys (API: ?governorate=alexandria).
GOVERNORATES = frozenset({
    "alexandria", "aswan", "asyut", "beheira", "beni_suef", "cairo", "dakahlia", "damietta",
    "faiyum", "gharbia", "giza", "ismailia", "kafr_el_sheikh", "luxor", "matrouh", "minya",
    "monufia", "new_valley", "north_sinai", "port_said", "qalyubia", "qena", "red_sea",
    "sharqia", "sohag", "south_sinai", "suez",
})  # fmt: skip
EARLIEST_BIRTH_DATE = date(1900, 1, 1)
COUNTRY_CODE = re.compile(r"[A-Z]{3}")  # ISO 3166-1 alpha-3: EGY


class AthleteGender(StrEnum):
    MEN = "m"
    WOMEN = "f"


class AthleteStatus(StrEnum):
    ACTIVE = "active"
    MERGED = "merged"


class NameLang(StrEnum):
    AR = "ar"
    EN = "en"


class AliasKind(StrEnum):
    SPELLING = "spelling"  # how the athlete's name is written, including past spellings
    TRANSLITERATION = "transliteration"  # Mohamed / Mohammed
    SOURCE = "source"  # how one data source writes it


class OrganizationType(StrEnum):
    CLUB = "club"
    NATIONAL_TEAM = "national_team"
    FEDERATION = "federation"


class Keep(Enum):
    """Marks a field an update leaves as it is (None means "clear it")."""

    KEEP = "keep"


KEEP = Keep.KEEP


class AthletesError(Exception):
    """A rule of the athletes domain was broken; the message says which, in plain words."""


class InvalidAthleteError(AthletesError):
    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(f"{field}: {message}")


class AthleteNotFoundError(AthletesError):
    pass


class AthleteMergedError(AthletesError):
    pass


class OrganizationNotFoundError(AthletesError):
    pass


class ExternalIdTakenError(AthletesError):
    def __init__(self, source_key: str, external_id: str, owner: UUID) -> None:
        self.owner = owner
        super().__init__(f"{source_key} ID {external_id!r} already belongs to athlete {owner}")


class OverlappingAffiliationError(AthletesError):
    pass


@dataclass(frozen=True)
class AthleteNames:
    """Given and family names; at least one language must have both."""

    given_ar: str | None = None
    family_ar: str | None = None
    given_en: str | None = None
    family_en: str | None = None

    @property
    def full_ar(self) -> str | None:
        return f"{self.given_ar} {self.family_ar}" if self.given_ar and self.family_ar else None

    @property
    def full_en(self) -> str | None:
        return f"{self.given_en} {self.family_en}" if self.given_en and self.family_en else None

    def full_names(self) -> list[tuple[str, NameLang]]:
        names = [(self.full_ar, NameLang.AR), (self.full_en, NameLang.EN)]
        return [(name, lang) for name, lang in names if name]

    def filled_from(self, other: "AthleteNames") -> "AthleteNames":
        """These names, with a language they lack taken whole from ``other``."""
        use_other_ar = not self.full_ar and other.full_ar
        use_other_en = not self.full_en and other.full_en
        arabic = other if use_other_ar else self
        english = other if use_other_en else self
        return AthleteNames(arabic.given_ar, arabic.family_ar, english.given_en, english.family_en)

    def cleaned(self) -> "AthleteNames":
        def clean(value: str | None) -> str | None:
            return " ".join(value.split()) or None if value else None

        return AthleteNames(
            clean(self.given_ar), clean(self.family_ar), clean(self.given_en), clean(self.family_en)
        )


@dataclass(frozen=True)
class NewAthlete:
    names: AthleteNames
    gender: AthleteGender
    birth_date: date | None = None
    governorate: str | None = None


@dataclass(frozen=True)
class Athlete:
    id: UUID
    slug: str
    names: AthleteNames
    gender: AthleteGender
    birth_date: date | None
    governorate: str | None
    photo_key: str | None
    status: AthleteStatus
    merged_into_id: UUID | None


@dataclass(frozen=True)
class AthleteChanges:
    """What an update changes; ``KEEP`` leaves a field as it is."""

    names: AthleteNames | Keep = KEEP
    gender: AthleteGender | Keep = KEEP
    birth_date: date | Keep | None = KEEP
    governorate: str | Keep | None = KEEP
    photo_key: str | Keep | None = KEEP


@dataclass(frozen=True)
class Organization:
    id: UUID
    type: OrganizationType
    name_ar: str
    name_en: str
    country: str  # ISO 3166-1 alpha-3: EGY


@dataclass(frozen=True)
class Affiliation:
    id: UUID
    athlete_id: UUID
    organization_id: UUID
    organization_type: OrganizationType
    sport_key: str
    valid_from: date
    valid_to: date | None  # None: still current

    def clashes_with(self, other: "Affiliation") -> bool:
        """Held at once for the same sport and kind (two clubs at a time): one athlete can't."""
        if (self.sport_key, self.organization_type) != (other.sport_key, other.organization_type):
            return False
        ends, other_ends = self.valid_to or date.max, other.valid_to or date.max
        return self.valid_from < other_ends and other.valid_from < ends


@dataclass(frozen=True)
class MergeSummary:
    external_ids_moved: int
    affiliations_moved: int
    affiliations_dropped: tuple[UUID, ...]  # the duplicate's, clashing with the survivor's own


@dataclass(frozen=True)
class NameMatch:
    athlete_id: UUID
    score: float  # trigram similarity of the closest alias, 0 to 1


def check_names(names: AthleteNames) -> None:
    if not names.full_names():
        raise InvalidAthleteError("names", "give a given and family name in Arabic or English")


def check_birth_date(birth_date: date | None, today: date) -> None:
    if birth_date is not None and not EARLIEST_BIRTH_DATE <= birth_date <= today:
        raise InvalidAthleteError("birth_date", f"{birth_date} is not a plausible date of birth")


def check_governorate(governorate: str | None) -> None:
    if governorate is not None and governorate not in GOVERNORATES:
        raise InvalidAthleteError(
            "governorate", f"{governorate!r} is not an Egyptian governorate key"
        )


def check_new_athlete(new: NewAthlete, today: date) -> None:
    check_names(new.names)
    check_birth_date(new.birth_date, today)
    check_governorate(new.governorate)


def base_slug(names: AthleteNames, athlete_id: UUID) -> str:
    """From the English name; an Arabic-only athlete gets ``athlete-<short id>`` until renamed."""
    return slugify(names.full_en or "") or f"athlete-{athlete_id.hex[-8:]}"


def check_period(valid_from: date, valid_to: date | None) -> None:
    if valid_to is not None and valid_to <= valid_from:
        raise InvalidAthleteError("valid_to", "must be after valid_from")


def check_country(country: str) -> None:
    if not COUNTRY_CODE.fullmatch(country):
        raise InvalidAthleteError(
            "country", f"{country!r} is not a three-letter country code like EGY"
        )
