"""What the public sees (API contracts, "Public API"): read models and the rules that shape them.

Published data only. Names always come in both languages (``_ar``, ``_en``); ``display_name``
is added in the language asked for. Athletes' privacy (CLAUDE.md invariants): no date of birth
on public pages at all, the birth year for adults only, nothing for anyone under 18.

Plain data and rules only: no web framework, no database.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field

ADULT_AGE = 18
type Lang = Literal["ar", "en"]
DEFAULT_LANG: Lang = "en"


def age_on(birth_date: date, day: date) -> int:
    before_birthday = (day.month, day.day) < (birth_date.month, birth_date.day)
    return day.year - birth_date.year - before_birthday


def public_birth_year(birth_date: date | None, today: date) -> int | None:
    """The birth year for an adult; nothing for a minor or an unknown date."""
    if birth_date is None or age_on(birth_date, today) < ADULT_AGE:
        return None
    return birth_date.year


def pick_lang(query: str | None, accept_language: str | None) -> Lang:
    """``?lang=`` first, then the first language in ``Accept-Language``; English by default."""
    if query in ("ar", "en"):
        return query  # type: ignore[return-value]
    for part in (accept_language or "").split(","):
        tag = part.split(";")[0].strip().lower()
        if tag.startswith("ar"):
            return "ar"
        if tag.startswith("en"):
            return "en"
    return DEFAULT_LANG


def display(name_ar: str | None, name_en: str | None, lang: Lang) -> str:
    first, second = (name_ar, name_en) if lang == "ar" else (name_en, name_ar)
    return first or second or ""


# ---------------------------------------------------------------- read models


class Named(BaseModel):
    name_ar: str | None
    name_en: str | None
    display_name: str


class SportRef(Named):
    key: str


class DisciplineOut(Named):
    key: str


class CategoryOut(Named):
    key: str
    gender: str = Field(examples=["f"])
    age_group: str = Field(examples=["senior"])


class SportOut(SportRef):
    disciplines: list[DisciplineOut]
    categories: list[CategoryOut]
    current_schema_version: int
    schema_versions: list[int]
    has_matches: bool


class SportList(BaseModel):
    items: list[SportOut]


class AthleteRef(Named):
    id: UUID
    slug: str


class AthleteSummary(AthleteRef):
    gender: str
    sports: list[str]


class AthleteSearchPage(BaseModel):
    items: list[AthleteSummary]
    estimated_total: int = Field(description="Meilisearch's estimate of all matches")
    next_cursor: str | None = Field(description="Pass as ?cursor= for the next page")


class PerformanceOut(BaseModel):
    value: float
    unit: str = Field(examples=["ms", "points", "placement", "kg"])


class CompetitionRef(Named):
    id: UUID
    level: str
    country: str


class EventRef(BaseModel):
    id: UUID
    event_date: date
    discipline: str
    category: str
    round: str


class ResultOut(BaseModel):
    id: UUID
    status: str = Field(examples=["published"])
    athlete: AthleteRef
    competition: CompetitionRef
    event: EventRef
    sport: str
    rank: int | None
    performance: PerformanceOut | None
    payload: dict[str, object]
    schema_version: int
    source_url: str | None
    supersedes: UUID | None
    superseded_by: UUID | None
    retraction_reason: str | None
    published_at: datetime


class ResultPage(BaseModel):
    items: list[ResultOut]
    next_cursor: str | None = Field(description="Pass as ?cursor= for the next page")


class AffiliationOut(BaseModel):
    organization: Named
    organization_type: str
    sport: str
    since: date


class AthleteRankingOut(BaseModel):
    sport: str
    discipline: str
    category: str
    season: str
    rank: int


class RecordHeld(BaseModel):
    sport: str
    discipline: str
    category: str
    condition: str
    result_id: UUID
    performance: PerformanceOut
    set_on: date


class AthleteProfile(AthleteRef):
    gender: str
    birth_year: int | None = Field(description="Adults only; never a full date of birth")
    governorate: str | None
    sports: list[str]
    current_affiliations: list[AffiliationOut]
    latest_results: list[ResultOut]
    rankings: list[AthleteRankingOut]
    records: list[RecordHeld]


class CompetitionOut(CompetitionRef):
    sport: str
    start_date: date
    end_date: date
    city: str | None


class CompetitionPage(BaseModel):
    items: list[CompetitionOut]
    next_cursor: str | None


class CompetitionDetail(CompetitionOut):
    events: list[EventRef]


class EventResults(BaseModel):
    event: EventRef
    competition: CompetitionRef
    items: list[ResultOut]


class RankingRowOut(BaseModel):
    rank: int
    athlete: AthleteRef
    performance: PerformanceOut
    best_result_id: UUID


class RankingOut(BaseModel):
    sport: str
    discipline: str
    category: str
    season: str
    computed_at: datetime | None
    items: list[RankingRowOut]


class RecordOut(BaseModel):
    discipline: str
    category: str
    condition: str
    current: bool
    athlete: AthleteRef
    performance: PerformanceOut
    set_on: date
    result_id: UUID


class RecordList(BaseModel):
    sport: str
    items: list[RecordOut]
