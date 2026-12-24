"""The curation domain: getting results from a CSV or a source adapter to published, through a
review nobody can skip alone.

The result lifecycle has seven states (domain model), four while staged and three once published:

    staged result:  pending → verified → published      or  rejected
    result:         published → superseded | retracted   (competitions module)

Publishing is the only way into ``result``. Whoever entered a staged result can't verify it, and
only editors verify, reject and publish (CLAUDE.md invariants). Plain data and rules only.
"""

import csv
import hashlib
import io
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from enum import StrEnum
from typing import Final
from uuid import UUID

from abtal.sports.contracts import (
    CompetitionLevel,
    JsonObject,
    SportPlugin,
    StagedMatchIn,
    StagedResultIn,
    ValidationIssue,
)
from abtal.sports.contracts import EventRound as EventRound  # one set of rounds, from the kernel
from abtal.sports.schemas import example_row, payload_from_row, validate_against


class BatchKind(StrEnum):
    ADAPTER = "adapter"
    CSV = "csv"
    MANUAL = "manual"


class BatchStatus(StrEnum):
    RECEIVED = "received"  # stored, waiting for the worker to stage its rows
    STAGED = "staged"
    FAILED = "failed"  # nothing staged: see the batch's error


class ReviewStatus(StrEnum):
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"
    PUBLISHED = "published"


class MatchStatus(StrEnum):
    UNMATCHED = "unmatched"  # no likely athlete: a curator picks one or creates one
    SUGGESTED = "suggested"  # likely athletes listed as candidates; a curator confirms
    CONFIRMED = "confirmed"  # an existing athlete, confirmed by a curator or a linked source ID
    NEW = "new"  # a curator created a new athlete for this row


# ---------------------------------------------------------------- errors


class CurationError(Exception):
    """A curation rule was broken; the message says which."""


class NotAllowedError(CurationError):
    """The caller's role doesn't allow this action."""


class SelfVerificationError(CurationError):
    pass


class BatchNotFoundError(CurationError):
    pass


class StagedResultNotFoundError(CurationError):
    pass


class InvalidInputError(CurationError):
    def __init__(self, field: str, message: str) -> None:
        self.field = field
        super().__init__(f"{field}: {message}")


class InvalidEntryError(CurationError):
    """A result entered by hand breaks its sport's rules: every problem, to fix in the form."""

    def __init__(self, issues: Sequence[ValidationIssue]) -> None:
        self.issues = tuple(issues)
        super().__init__("; ".join(f"{i.pointer}: {i.message}" for i in self.issues))


class InvalidTransitionError(CurationError):
    """Not possible in the staged result's current review state."""


class NotReadyError(CurationError):
    """The staged result still has problems or no athlete."""


# ---------------------------------------------------------------- staged results


@dataclass(frozen=True)
class AthleteFields:
    """The athlete as the CSV wrote them; matching decides who they are."""

    name_en: str | None = None
    name_ar: str | None = None
    birth_date: date | None = None
    club: str | None = None
    external_id: str | None = None  # "<source>:<id>", e.g. "uipm:EGY-0042"

    def names(self) -> list[str]:
        return [name for name in (self.name_en, self.name_ar) if name]


@dataclass(frozen=True)
class RowDraft:
    """One CSV row, read and checked, ready to stage. Issues don't stop it being staged: a curator
    sees them in the review queue."""

    row_number: int  # 2 for the first row after the header, as a spreadsheet shows it
    source_ref: str
    source_url: str | None
    competition_name_en: str | None
    competition_name_ar: str | None
    competition_level: CompetitionLevel
    event_date: date | None
    discipline_key: str | None
    category_key: str | None
    round: EventRound
    athlete: AthleteFields
    rank: int | None
    payload: JsonObject
    schema_version: int
    issues: tuple[ValidationIssue, ...]


@dataclass(frozen=True)
class Candidate:
    athlete_id: UUID
    score: float  # 0 to 1
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class StagedResult:
    id: UUID
    batch_id: UUID
    external_key: str
    row_number: int | None
    sport_key: str
    source_url: str | None
    competition_name_en: str | None
    competition_name_ar: str | None
    competition_level: CompetitionLevel
    event_date: date | None
    discipline_key: str | None
    category_key: str | None
    round: EventRound
    athlete: AthleteFields
    rank: int | None
    payload: JsonObject
    schema_version: int
    validation_errors: tuple[ValidationIssue, ...]
    match_status: MatchStatus
    athlete_id: UUID | None
    review_status: ReviewStatus
    entered_by: str
    verified_by: str | None
    rejection_reason: str | None
    result_id: UUID | None
    candidates: tuple[Candidate, ...] = ()
    edited_by: tuple[str, ...] = ()  # who changed it before review: they can't verify it either
    source_document_id: UUID | None = None  # the stored page an adapter read it from


@dataclass(frozen=True)
class SkippedRow:
    """A row that couldn't be staged at all (no source_ref, or a repeat within the file)."""

    row_number: int
    issues: tuple[ValidationIssue, ...]


@dataclass(frozen=True)
class Batch:
    id: UUID
    kind: BatchKind
    source_key: str
    sport_key: str
    filename: str | None
    started_by: str
    status: BatchStatus
    row_count: int = 0
    staged_count: int = 0  # rows staged by this batch, with or without problems
    invalid_count: int = 0  # rows with problems: staged with them, or skipped
    duplicate_count: int = 0  # rows an earlier upload already staged (same source_ref)
    skipped: tuple[SkippedRow, ...] = ()
    error: str | None = None
    created_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True)
class StagedFilter:
    batch_id: UUID | None = None
    review_status: ReviewStatus | None = None
    match_status: MatchStatus | None = None
    sport_key: str | None = None
    athlete_external_id: str | None = None  # one source athlete's rows: "enwiki:Mostafa_Asal"


@dataclass(frozen=True)
class PublishOutcome:
    staged_result_id: UUID
    result_id: UUID | None = None
    error: Exception | None = field(default=None, compare=False)

    @property
    def published(self) -> bool:
        return self.result_id is not None


# ---------------------------------------------------------------- the CSV format

CSV_SOURCE_KEY: Final = "csv"
MANUAL_SOURCE_KEY: Final = "manual"  # results entered one at a time, in a form (US-10)
REQUIRED_COLUMNS: Final = (
    "source_ref",
    "competition_name_en",
    "event_date",
    "discipline",
    "category",
    "rank",
)
OPTIONAL_COLUMNS: Final = (
    "source_url",
    "source_file",
    "competition_name_ar",
    "competition_level",  # local, national (default), continental or world
    "round",  # heat, semi, final (default) or draw
    "athlete_name_en",
    "athlete_name_ar",
    "athlete_birth_date",
    "athlete_club",
    "athlete_external_id",
)
EXTERNAL_ID: Final = re.compile(r"^[a-z][a-z0-9_]*:\S+$")


# The template's common columns with an example each (API contracts, "CSV import format").
# source_file is left out: uploaded source files aren't supported yet.
TEMPLATE_EXAMPLES: Final = {
    "source_ref": "nats-2026-row-1",
    "source_url": "https://federation.example/results/nationals-2026.pdf",
    "competition_name_en": "National Championships 2026",
    "competition_name_ar": "بطولة الجمهورية 2026",
    "competition_level": "national",
    "round": "final",
    "event_date": "2026-10-14",
    "athlete_name_en": "Mariam Adel",
    "athlete_name_ar": "مريم عادل",
    "athlete_birth_date": "2003-05-02",
    "athlete_club": "Smouha SC",
    "athlete_external_id": "",
    "rank": "1",
}


def csv_template(sport: SportPlugin) -> str:
    """A sport's import template: the header and one example row, the sport's columns from its
    ``csv_mapping()`` so the template never drifts from the schema."""
    mapping = sport.csv_mapping()
    discipline = mapping.example_discipline
    category = sport.categories[0].key if sport.categories else ""
    common = {"discipline": discipline, "category": category}
    columns = [
        *REQUIRED_COLUMNS,
        *(name for name in OPTIONAL_COLUMNS if name != "source_file"),
    ]
    example = {name: common.get(name, TEMPLATE_EXAMPLES.get(name, "")) for name in columns}
    example |= example_row(mapping)
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(example), lineterminator="\n")
    writer.writeheader()
    writer.writerow(example)
    return out.getvalue()


def external_key(sport_key: str, source_ref: str) -> str:
    """Unique across sources: a re-upload of the same row is recognised, never staged twice."""
    return f"{CSV_SOURCE_KEY}:{sport_key}:{source_ref}"


def read_csv(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """The header and the rows of an upload. Refuses anything that isn't a UTF-8 CSV whose header
    has every required column: those problems concern the whole file, not one row."""
    try:
        text = content.decode("utf-8-sig")  # Excel adds a byte-order mark
    except UnicodeDecodeError as exc:
        raise InvalidInputError("file", f"is not UTF-8 text (byte {exc.start})") from exc
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [name.strip() for name in reader.fieldnames or []]
    if not header:
        raise InvalidInputError("file", "is empty: the first line must be the header")
    repeated = sorted({name for name in header if header.count(name) > 1})
    if repeated:
        raise InvalidInputError("file", f"header repeats {', '.join(repeated)}")
    missing = [name for name in REQUIRED_COLUMNS if name not in header]
    if missing:
        raise InvalidInputError("file", f"header is missing {', '.join(missing)}")
    reader.fieldnames = header
    rows = [{k: (v or "") for k, v in row.items() if isinstance(k, str)} for row in reader]
    return header, rows


def draft_rows(
    rows: Sequence[Mapping[str, str]], sport: SportPlugin
) -> tuple[list[RowDraft], list[SkippedRow]]:
    """Read every row with the sport's CSV mapping and rules. A row without a usable source_ref,
    or repeating an earlier row's, is skipped; every other row is drafted, issues and all."""
    drafts: list[RowDraft] = []
    skipped: list[SkippedRow] = []
    first_row_of: dict[str, int] = {}
    for number, row in enumerate(rows, start=2):
        ref = (row.get("source_ref") or "").strip()
        if not ref:
            skipped.append(SkippedRow(number, (_issue("source_ref", "is required"),)))
        elif ref in first_row_of:
            message = f"repeats row {first_row_of[ref]}'s source_ref {ref!r}"
            skipped.append(SkippedRow(number, (_issue("source_ref", message),)))
        else:
            first_row_of[ref] = number
            drafts.append(draft_row(number, row, sport))
    return drafts, skipped


def draft_row(number: int, row: Mapping[str, str], sport: SportPlugin) -> RowDraft:
    issues: list[ValidationIssue] = []

    def cell(name: str) -> str | None:
        return " ".join((row.get(name) or "").split()) or None

    def required(name: str) -> str | None:
        value = cell(name)
        if value is None:
            issues.append(_issue(name, "is required"))
        return value

    source_url = cell("source_url")
    if source_url is None:
        detail = (
            "uploaded source files are not supported yet: give the source_url"
            if cell("source_file")
            else "is required: where a curator can check this result"
        )
        issues.append(_issue("source_url", detail))
    elif not source_url.startswith(("https://", "http://")):
        issues.append(_issue("source_url", f"{source_url!r} is not a web address"))

    discipline = required("discipline")
    if discipline and discipline not in {d.key for d in sport.disciplines}:
        issues.append(_issue("discipline", f"{sport.key} has no discipline {discipline!r}"))
    category = required("category")
    if category and category not in {c.key for c in sport.categories}:
        issues.append(_issue("category", f"{sport.key} has no category {category!r}"))

    mapping = sport.csv_mapping()
    payload, payload_issues = payload_from_row(mapping, row)
    payload_issues = [ValidationIssue("/payload" + i.pointer, i.message) for i in payload_issues]
    issues.extend(payload_issues)
    if not payload_issues:
        # The sport's full rules need a known discipline; without one, the schema still applies,
        # so the curator sees every problem in one go.
        if discipline in {d.key for d in sport.disciplines}:
            sport_issues = sport.validate(payload, mapping.schema_version, discipline)
        else:
            sport_issues = validate_against(sport.schemas[mapping.schema_version], payload)
        issues.extend(ValidationIssue("/payload" + i.pointer, i.message) for i in sport_issues)

    athlete = AthleteFields(
        name_en=cell("athlete_name_en"),
        name_ar=cell("athlete_name_ar"),
        birth_date=_date(cell("athlete_birth_date"), "athlete_birth_date", issues),
        club=cell("athlete_club"),
        external_id=_external_id(cell("athlete_external_id"), issues),
    )
    if not athlete.names():
        issues.append(_issue("athlete_name_en", "give athlete_name_en, athlete_name_ar or both"))

    return RowDraft(
        row_number=number,
        source_ref=" ".join((row.get("source_ref") or "").split()),
        source_url=source_url,
        competition_name_en=required("competition_name_en"),
        competition_name_ar=cell("competition_name_ar"),
        competition_level=_choice(
            cell("competition_level"), CompetitionLevel, CompetitionLevel.NATIONAL, issues
        ),
        event_date=_date(required("event_date"), "event_date", issues),
        discipline_key=discipline,
        category_key=category,
        round=_choice(cell("round"), EventRound, EventRound.FINAL, issues),
        athlete=athlete,
        rank=_rank(required("rank"), issues),
        payload=payload,
        schema_version=mapping.schema_version,
        issues=tuple(sorted(issues, key=lambda i: (i.pointer, i.message))),
    )


def _issue(column: str, message: str) -> ValidationIssue:
    return ValidationIssue("/" + column, message)


def _date(raw: str | None, column: str, issues: list[ValidationIssue]) -> date | None:
    if raw is None:
        return None
    try:
        return date.fromisoformat(raw)
    except ValueError:
        issues.append(_issue(column, f"{raw!r} is not a date like 2026-10-14"))
        return None


def _rank(raw: str | None, issues: list[ValidationIssue]) -> int | None:
    if raw is None:
        return None
    if not raw.isdigit() or int(raw) < 1:
        issues.append(_issue("rank", f"{raw!r} is not a placing (1 or more)"))
        return None
    return int(raw)


def _choice[E: StrEnum](
    raw: str | None, kind: type[E], default: E, issues: list[ValidationIssue]
) -> E:
    if raw is None:
        return default
    try:
        return kind(raw.lower())
    except ValueError:
        column = "competition_level" if kind is CompetitionLevel else "round"
        allowed = ", ".join(member.value for member in kind)
        issues.append(_issue(column, f"{raw!r} is not one of {allowed}"))
        return default


def _external_id(raw: str | None, issues: list[ValidationIssue]) -> str | None:
    if raw is None:
        return None
    if not EXTERNAL_ID.fullmatch(raw):
        issues.append(_issue("athlete_external_id", f"{raw!r} is not like uipm:EGY-0042"))
        return None
    return raw


# ---------------------------------------------------------------- source adapters


@dataclass(frozen=True)
class FetchedPage:
    """One page of an adapter run: where it came from, where its copy is kept, what it held."""

    url: str
    fetched_at: datetime
    content_hash: str
    snapshot_key: str  # the document store's key for the copy
    items: tuple[StagedResultIn | StagedMatchIn, ...]


@dataclass(frozen=True)
class SourceRun:
    """What one adapter run brings to curation: the pages it fetched and parsed, and the ones it
    couldn't (\"<url>: <why>\")."""

    source_key: str
    pages: tuple[FetchedPage, ...]
    failures: tuple[str, ...] = ()


def adapter_subject(source_key: str) -> str:
    """Who entered an adapter's rows: never a person, so any editor may verify them."""
    return f"adapter:{source_key}"


def source_item_problem(
    source_key: str, item: StagedResultIn | StagedMatchIn
) -> ValidationIssue | None:
    """Why an item from a source can't be staged at all; None when it can."""
    if isinstance(item, StagedMatchIn):
        return ValidationIssue("", "matches are not staged yet: they arrive with head-to-heads")
    if not item.external_key.startswith(f"{source_key}:"):
        return ValidationIssue("/external_key", f"must start with {source_key + ':'!r}")
    if item.athlete.nation != "EGY":
        return ValidationIssue("/athlete/nation", "only athletes representing Egypt are staged")
    return None


def draft_source_item(position: int, item: StagedResultIn, sport: SportPlugin) -> RowDraft:
    """A source's result, checked like a CSV row: problems are listed for the curator, and
    don't stop it being staged. ``position`` counts items across the run, from 1."""
    issues: list[ValidationIssue] = []
    event, athlete = item.event, item.athlete
    if not item.source_url.startswith(("https://", "http://")):
        issues.append(_issue("source_url", f"{item.source_url!r} is not a web address"))
    disciplines = {d.key for d in sport.disciplines}
    if event.discipline not in disciplines:
        issues.append(_issue("discipline", f"{sport.key} has no discipline {event.discipline!r}"))
    if event.category not in {c.key for c in sport.categories}:
        issues.append(_issue("category", f"{sport.key} has no category {event.category!r}"))
    if event.discipline in disciplines:
        sport_issues = sport.validate(item.payload, item.schema_version, event.discipline)
    elif item.schema_version in sport.schemas:
        sport_issues = validate_against(sport.schemas[item.schema_version], item.payload)
    else:
        sport_issues = [ValidationIssue("", f"unknown schema version {item.schema_version}")]
    issues.extend(ValidationIssue("/payload" + i.pointer, i.message) for i in sport_issues)
    if item.rank is not None and item.rank < 1:
        issues.append(_issue("rank", f"{item.rank} is not a placing (1 or more)"))
    fields = AthleteFields(
        name_en=_clean(athlete.name_en),
        name_ar=_clean(athlete.name_ar),
        birth_date=athlete.birth_date,
        club=_clean(athlete.club),
        external_id=_external_id(_clean(athlete.external_id), issues),
    )
    if not fields.names():
        issues.append(_issue("athlete_name_en", "the source gave no name for the athlete"))
    name_en = _clean(event.competition_name_en)
    if name_en is None:
        issues.append(_issue("competition_name_en", "is required"))
    return RowDraft(
        row_number=position,
        source_ref=item.external_key,
        source_url=item.source_url,
        competition_name_en=name_en,
        competition_name_ar=_clean(event.competition_name_ar),
        competition_level=event.competition_level,
        event_date=event.event_date,
        discipline_key=event.discipline,
        category_key=event.category,
        round=event.round,
        athlete=fields,
        rank=item.rank,
        payload=item.payload,
        schema_version=item.schema_version,
        issues=tuple(sorted(issues, key=lambda i: (i.pointer, i.message))),
    )


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    return " ".join(text.split()) or None


# ---------------------------------------------------------------- athlete matching

# Domain model, "Athlete matching": 0.85 or more is the top suggestion, 0.6 to 0.85 a possible
# match, below 0.6 not suggested. Names alone never confirm. Tuned after the first real imports.
TOP_SUGGESTION: Final = 0.85
POSSIBLE_MATCH: Final = 0.6
NAME_WEIGHT: Final = 0.7
BIRTH_DATE_WEIGHT: Final = 0.3


class BirthDateCheck(StrEnum):
    SAME = "same"
    DIFFERENT = "different"
    UNKNOWN = "unknown"  # missing on either side


def compare_birth_dates(staged: date | None, known: date | None) -> BirthDateCheck:
    if staged is None or known is None:
        return BirthDateCheck.UNKNOWN
    return BirthDateCheck.SAME if staged == known else BirthDateCheck.DIFFERENT


def match_score(name_similarity: float, birth: BirthDateCheck) -> float:
    """Name similarity (0 to 1, trigram) and date of birth into one score. An identical name with
    an unknown date of birth reaches the top suggestion; with a different date it doesn't."""
    birth_part = {BirthDateCheck.SAME: 1.0, BirthDateCheck.UNKNOWN: 0.5}.get(birth, 0.0)
    return round(NAME_WEIGHT * name_similarity + BIRTH_DATE_WEIGHT * birth_part, 2)


def split_external_id(value: str) -> tuple[str, str]:
    source, _, ident = value.partition(":")
    return source, ident


# ---------------------------------------------------------------- review rules


def check_can_match(staged: StagedResult) -> None:
    if staged.review_status is not ReviewStatus.PENDING:
        raise InvalidTransitionError(
            f"staged result {staged.id} is {staged.review_status.value}: only pending results "
            "can be matched"
        )


def check_can_verify(staged: StagedResult, editor_subject: str) -> None:
    if staged.review_status is not ReviewStatus.PENDING:
        raise InvalidTransitionError(
            f"staged result {staged.id} is {staged.review_status.value}, not pending"
        )
    if staged.entered_by == editor_subject:
        raise SelfVerificationError(
            f"Staged result {staged.id} was entered by you. Another editor must verify it."
        )
    if editor_subject in staged.edited_by:
        raise SelfVerificationError(
            f"Staged result {staged.id} was edited by you. Another editor must verify it."
        )
    if staged.validation_errors:
        raise NotReadyError(
            f"staged result {staged.id} has {len(staged.validation_errors)} problem(s) to fix"
        )
    if staged.match_status not in {MatchStatus.CONFIRMED, MatchStatus.NEW}:
        raise NotReadyError(f"staged result {staged.id} has no confirmed athlete yet")


@dataclass(frozen=True)
class StagedEdit:
    """A curator's fix to a staged result before review (US-11): only the fields given change.
    Who the athlete is stays the source's word; matching is how a curator says who they are."""

    source_url: str | None = None
    competition_name_en: str | None = None
    competition_name_ar: str | None = None
    competition_level: CompetitionLevel | None = None
    event_date: date | None = None
    discipline_key: str | None = None
    category_key: str | None = None
    round: EventRound | None = None
    rank: int | None = None
    payload: JsonObject | None = None

    def changes(self) -> dict[str, object]:
        return {name: value for name, value in vars(self).items() if value is not None}


def check_can_edit(staged: StagedResult) -> None:
    if staged.review_status is not ReviewStatus.PENDING:
        raise InvalidTransitionError(
            f"staged result {staged.id} is {staged.review_status.value}: only pending results "
            "can be edited"
        )


def edited(staged: StagedResult, edit: StagedEdit, sport: SportPlugin, by: str) -> StagedResult:
    """``staged`` with ``edit`` applied and its problems found again, the athlete's kept."""
    changes = edit.changes()
    if not changes:
        raise InvalidInputError("body", "give at least one field to change")
    for name in ("competition_name_en", "competition_name_ar", "source_url"):
        if name in changes:
            changes[name] = _clean(str(changes[name]))
    updated = replace(staged, **changes)  # type: ignore[arg-type]
    athlete_issues = tuple(
        issue for issue in staged.validation_errors if issue.pointer.startswith("/athlete_")
    )
    issues = sorted(
        (*athlete_issues, *row_issues(updated, sport)), key=lambda i: (i.pointer, i.message)
    )
    editors = staged.edited_by if by in staged.edited_by else (*staged.edited_by, by)
    return replace(updated, validation_errors=tuple(issues), edited_by=editors)


def row_issues(staged: StagedResult, sport: SportPlugin) -> list[ValidationIssue]:
    """What is wrong with a staged result's event and result fields, as when it was staged."""
    issues: list[ValidationIssue] = []
    if staged.source_url is None:
        issues.append(_issue("source_url", "is required: where a curator can check this result"))
    elif not staged.source_url.startswith(("https://", "http://")):
        issues.append(_issue("source_url", f"{staged.source_url!r} is not a web address"))
    if staged.competition_name_en is None:
        issues.append(_issue("competition_name_en", "is required"))
    if staged.event_date is None:
        issues.append(_issue("event_date", "is required"))
    disciplines = {d.key for d in sport.disciplines}
    if staged.discipline_key is None:
        issues.append(_issue("discipline", "is required"))
    elif staged.discipline_key not in disciplines:
        issues.append(
            _issue("discipline", f"{sport.key} has no discipline {staged.discipline_key!r}")
        )
    if staged.category_key is None:
        issues.append(_issue("category", "is required"))
    elif staged.category_key not in {c.key for c in sport.categories}:
        issues.append(_issue("category", f"{sport.key} has no category {staged.category_key!r}"))
    if staged.rank is not None and staged.rank < 1:
        issues.append(_issue("rank", f"{staged.rank} is not a placing (1 or more)"))
    elif staged.rank is None and staged.external_key.startswith(
        (f"{CSV_SOURCE_KEY}:", f"{MANUAL_SOURCE_KEY}:")
    ):
        issues.append(_issue("rank", "is required"))
    issues.extend(_payload_issues(staged, sport))
    return issues


def _payload_issues(staged: StagedResult, sport: SportPlugin) -> list[ValidationIssue]:
    if staged.discipline_key in {d.key for d in sport.disciplines}:
        found = sport.validate(staged.payload, staged.schema_version, staged.discipline_key)
    elif staged.schema_version in sport.schemas:
        found = validate_against(sport.schemas[staged.schema_version], staged.payload)
    else:
        found = [ValidationIssue("", f"unknown schema version {staged.schema_version}")]
    return [ValidationIssue("/payload" + i.pointer, i.message) for i in found]


def check_can_reject(staged: StagedResult) -> None:
    if staged.review_status not in {ReviewStatus.PENDING, ReviewStatus.VERIFIED}:
        raise InvalidTransitionError(
            f"staged result {staged.id} is {staged.review_status.value}: it can't be rejected"
        )


def check_can_publish(staged: StagedResult) -> None:
    if staged.review_status is not ReviewStatus.VERIFIED:
        raise InvalidTransitionError(
            f"staged result {staged.id} is {staged.review_status.value}: only verified results "
            "can be published"
        )


# ---------------------------------------------------------------- bulk curation (build step 15d)


@dataclass(frozen=True)
class MergeOutcome:
    into_athlete_id: UUID
    results_moved: int  # published results republished as the survivor's
    staged_moved: int  # staged results under review that now name the survivor


class BulkSkipError(CurationError):
    """A bulk action leaves this source athlete for a person; the message says why."""


@dataclass(frozen=True)
class BulkMatchOutcome:
    """What "create athletes from source IDs" did: athletes created or found, rows matched, and
    the source athletes it left for a person (with the reason)."""

    athletes_created: int = 0
    athletes_linked: int = 0  # already on the platform under that source ID
    rows_matched: int = 0
    skipped: tuple[tuple[str, str], ...] = ()  # (source ID, why)


@dataclass(frozen=True)
class ApprovalOutcome:
    """What "approve all" did: rows verified, rows published, and the rest by reason."""

    verified: int = 0
    published: int = 0
    skipped: tuple[tuple[str, int], ...] = ()  # (reason, how many)
    failed: tuple[tuple[UUID, str], ...] = ()
    remaining: int = 0  # eligible rows left for the next call (one call approves a few hundred)


@dataclass(frozen=True)
class SourceGroup:
    """One source athlete's pending rows: the ID (or, without one, the name as written), how many
    rows, how many still wait for an athlete, and the athlete already matched, if any."""

    key: str
    external_id: str | None
    name_en: str | None
    name_ar: str | None
    rows: int
    unmatched: int
    athlete_id: UUID | None


@dataclass(frozen=True)
class NameGroup:
    """Pending rows without a source ID that carry one name as written, in one sport: what
    "create athletes from names" offers a curator. Only a curator decides that such a group is one
    person (domain model, "Athlete matching"); ``blocked`` says why the group can't be created in
    bulk, when it can't."""

    key: str  # name_group_key(...): stable while the rows are, safe in a form
    sport_key: str
    name_en: str | None
    name_ar: str | None
    rows: int
    competitions: int
    first_date: date | None
    last_date: date | None
    gender: str | None  # from the rows' categories; None when they don't agree
    blocked: str | None = None


def name_group_key(sport_key: str, name_en: str | None, name_ar: str | None) -> str:
    """Which name group a row belongs to: the sport and the names exactly as the source wrote
    them, as a short digest."""
    written = "\x1f".join((sport_key, name_en or "", name_ar or ""))
    return hashlib.sha256(written.encode()).hexdigest()[:16]


class SkipReason(StrEnum):
    ENTERED_BY_YOU = "entered_by_you"  # four eyes: another editor must verify it
    HAS_PROBLEMS = "has_problems"
    NO_ATHLETE = "no_athlete"


def approval_skip_reason(staged: StagedResult, editor_subject: str) -> SkipReason | None:
    """Why "approve all" must leave this row for a person; None when it may verify and publish
    it. The same checks as verifying one row (``check_can_verify``), as reasons, not errors."""
    if staged.review_status is ReviewStatus.VERIFIED:
        return None  # verified by someone: publishing is what's left
    if staged.entered_by == editor_subject or editor_subject in staged.edited_by:
        return SkipReason.ENTERED_BY_YOU
    if staged.validation_errors:
        return SkipReason.HAS_PROBLEMS
    if staged.match_status not in {MatchStatus.CONFIRMED, MatchStatus.NEW}:
        return SkipReason.NO_ATHLETE
    return None


def split_name(full: str | None) -> tuple[str, str] | None:
    """Given and family name from a full name as sources write it: the first word, then the rest
    ("Nour El Sherbini" -> "Nour", "El Sherbini"). None for one word: a person must decide."""
    words = (full or "").split()
    if len(words) < 2:  # noqa: PLR2004
        return None
    return words[0], " ".join(words[1:])


# ---------------------------------------------------------------- the audit log (US-14)


@dataclass(frozen=True)
class AuditFilter:
    entity_type: str | None = None  # "staged_result", "result", "athlete", "ingestion_batch"
    entity_id: str | None = None
    actor: str | None = None  # the actor's id: a Keycloak subject, or "adapter:uipm"
    since: datetime | None = None  # inclusive
    until: datetime | None = None  # exclusive


@dataclass(frozen=True)
class AuditEntry:
    id: int
    at: datetime
    actor: Mapping[str, object]  # {type, id, role}
    action: str  # "staged_result.verified"
    entity_type: str
    entity_id: str
    before: Mapping[str, object] | None
    after: Mapping[str, object] | None
