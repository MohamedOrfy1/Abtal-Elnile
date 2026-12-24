"""The curation API (``/curation/v1``, API contracts: "Curation API"), first slice: upload a CSV,
follow its batch, review staged results, match athletes, verify, reject and publish.

Routes stay thin: they authenticate the caller, open a unit of work and call the service, which
checks roles and rules. Domain errors become RFC 9457 problems with their own ``type``.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import service as curation
from abtal.modules.curation.domain import (
    ApprovalOutcome,
    AuditFilter,
    Batch,
    BatchNotFoundError,
    BulkMatchOutcome,
    Candidate,
    CurationError,
    InvalidEntryError,
    InvalidInputError,
    InvalidTransitionError,
    MatchStatus,
    NameGroup,
    NotAllowedError,
    NotReadyError,
    PublishOutcome,
    ReviewStatus,
    SelfVerificationError,
    SkipReason,
    SourceGroup,
    StagedEdit,
    StagedFilter,
    StagedResult,
    StagedResultNotFoundError,
)
from abtal.platform.db import Database
from abtal.platform.http.auth import CurrentPrincipal
from abtal.platform.http.problems import ProblemError
from abtal.platform.http.problems import ValidationIssue as ProblemIssue
from abtal.platform.settings import Settings
from abtal.platform.unit_of_work import unit_of_work
from abtal.sports.contracts import CompetitionLevel, EventRound
from abtal.sports.registry import PluginRegistry, UnknownPluginError

router = APIRouter(prefix="/curation/v1", tags=["curation"])

DEFAULT_PAGE, MAX_PAGE = 20, 100

# ---------------------------------------------------------------- errors as problems

_PROBLEMS: dict[type[Exception], tuple[int, str, str]] = {
    NotAllowedError: (403, "role-required", "Your role does not allow this"),
    SelfVerificationError: (403, "self-verification", "You cannot verify a result you entered"),
    BatchNotFoundError: (404, "not-found", "Not found"),
    StagedResultNotFoundError: (404, "not-found", "Not found"),
    athletes.AthleteNotFoundError: (404, "not-found", "Not found"),
    InvalidInputError: (422, "invalid-input", "The request can't be used as it is"),
    athletes.InvalidAthleteError: (422, "invalid-athlete", "The athlete's details are not valid"),
    InvalidTransitionError: (409, "invalid-transition", "Not possible in the current state"),
    NotReadyError: (409, "not-ready", "The staged result is not ready for that"),
    athletes.AthleteMergedError: (409, "athlete-merged", "That athlete was merged into another"),
    athletes.ExternalIdTakenError: (409, "external-id-taken", "The source ID is someone else's"),
    competitions.InvalidResultError: (422, "invalid-result", "The result breaks its sport's rules"),
    competitions.InvalidCompetitionError: (
        422,
        "invalid-competition",
        "The competition details are not valid",
    ),
    competitions.UnknownInCatalogError: (422, "unknown-in-catalog", "Not in the sport catalog"),
    competitions.ResultNotFoundError: (404, "not-found", "Not found"),
    competitions.ResultNotPublishedError: (
        409,
        "invalid-transition",
        "Not possible in the current state",
    ),
    UnknownPluginError: (422, "unknown-sport", "That sport's plug-in is not installed"),
}


def problem_for(error: Exception) -> ProblemError:
    if isinstance(error, InvalidEntryError):
        return ProblemError(
            422,
            "invalid-entry",
            "The result breaks its sport's rules",
            "Fix each field listed in errors.",
            [ProblemIssue(pointer="#/row" + i.pointer, detail=i.message) for i in error.issues],
        )
    for kind in type(error).__mro__:
        if kind in _PROBLEMS:
            status_code, slug, title = _PROBLEMS[kind]
            return ProblemError(status_code, slug, title, str(error))
    raise error


@contextmanager
def _as_problems() -> Iterator[None]:
    try:
        yield
    except (CurationError, athletes.AthletesError, competitions.CompetitionsError) as exc:
        raise problem_for(exc) from exc


# ---------------------------------------------------------------- dependencies


def _database(request: Request) -> Database:
    database: Database = request.app.state.database
    return database


def _plugins(request: Request) -> PluginRegistry:
    plugins: PluginRegistry = request.app.state.plugins
    return plugins


def _settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


Db = Annotated[Database, Depends(_database)]
Plugins = Annotated[PluginRegistry, Depends(_plugins)]
AppSettings = Annotated[Settings, Depends(_settings)]

# ---------------------------------------------------------------- models


class Issue(BaseModel):
    pointer: str = Field(examples=["/payload/placement_round"])
    message: str


class SkippedRowOut(BaseModel):
    row_number: int
    issues: list[Issue]


class BatchOut(BaseModel):
    id: UUID
    kind: str
    source_key: str
    sport: str
    filename: str | None
    started_by: str
    status: Literal["received", "staged", "failed"]
    rows: int = Field(description="Rows in the file")
    staged: int = Field(description="Rows this batch staged, with or without problems")
    invalid: int = Field(description="Rows with problems: staged with them, or skipped")
    duplicates: int = Field(description="Rows an earlier upload already staged")
    skipped: list[SkippedRowOut]
    error: str | None
    created_at: datetime | None
    completed_at: datetime | None

    @classmethod
    def of(cls, batch: Batch) -> "BatchOut":
        return cls(
            id=batch.id,
            kind=batch.kind.value,
            source_key=batch.source_key,
            sport=batch.sport_key,
            filename=batch.filename,
            started_by=batch.started_by,
            status=batch.status.value,
            rows=batch.row_count,
            staged=batch.staged_count,
            invalid=batch.invalid_count,
            duplicates=batch.duplicate_count,
            skipped=[
                SkippedRowOut(
                    row_number=s.row_number,
                    issues=[Issue(pointer=i.pointer, message=i.message) for i in s.issues],
                )
                for s in batch.skipped
            ],
            error=batch.error,
            created_at=batch.created_at,
            completed_at=batch.completed_at,
        )


class AthleteInOut(BaseModel):
    name_en: str | None
    name_ar: str | None
    birth_date: date | None
    club: str | None
    external_id: str | None


class CandidateOut(BaseModel):
    athlete_id: UUID
    score: float
    reasons: list[str]

    @classmethod
    def of(cls, candidate: Candidate) -> "CandidateOut":
        return cls(
            athlete_id=candidate.athlete_id,
            score=candidate.score,
            reasons=list(candidate.reasons),
        )


class StagedResultOut(BaseModel):
    id: UUID
    batch_id: UUID
    external_key: str
    row_number: int | None
    sport: str
    source_url: str | None
    competition_name_en: str | None
    competition_name_ar: str | None
    competition_level: str
    event_date: date | None
    discipline: str | None
    category: str | None
    round: str
    athlete_in: AthleteInOut = Field(description="The athlete as the source wrote them")
    rank: int | None
    payload: dict[str, Any]
    schema_version: int
    validation_errors: list[Issue]
    match_status: MatchStatus
    athlete_id: UUID | None
    candidates: list[CandidateOut]
    review_status: ReviewStatus
    entered_by: str
    edited_by: list[str] = Field(description="Who changed it before review: none may verify it")
    verified_by: str | None
    rejection_reason: str | None
    result_id: UUID | None

    @classmethod
    def of(cls, staged: StagedResult) -> "StagedResultOut":
        return cls(
            id=staged.id,
            batch_id=staged.batch_id,
            external_key=staged.external_key,
            row_number=staged.row_number,
            sport=staged.sport_key,
            source_url=staged.source_url,
            competition_name_en=staged.competition_name_en,
            competition_name_ar=staged.competition_name_ar,
            competition_level=staged.competition_level.value,
            event_date=staged.event_date,
            discipline=staged.discipline_key,
            category=staged.category_key,
            round=staged.round.value,
            athlete_in=AthleteInOut(
                name_en=staged.athlete.name_en,
                name_ar=staged.athlete.name_ar,
                birth_date=staged.athlete.birth_date,
                club=staged.athlete.club,
                external_id=staged.athlete.external_id,
            ),
            rank=staged.rank,
            payload=staged.payload,
            schema_version=staged.schema_version,
            validation_errors=[
                Issue(pointer=i.pointer, message=i.message) for i in staged.validation_errors
            ],
            match_status=staged.match_status,
            athlete_id=staged.athlete_id,
            candidates=[CandidateOut.of(c) for c in staged.candidates],
            review_status=staged.review_status,
            entered_by=staged.entered_by,
            edited_by=list(staged.edited_by),
            verified_by=staged.verified_by,
            rejection_reason=staged.rejection_reason,
            result_id=staged.result_id,
        )


class StagedResultPage(BaseModel):
    items: list[StagedResultOut]
    next_cursor: str | None = Field(
        description="Pass as ?cursor= for the next page; null at the end"
    )


class NewAthleteIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    given_name_ar: str | None = None
    family_name_ar: str | None = None
    given_name_en: str | None = None
    family_name_en: str | None = None
    gender: Literal["m", "f"]
    birth_date: date | None = None
    governorate: str | None = Field(default=None, examples=["alexandria"])

    def to_domain(self) -> athletes.NewAthlete:
        return athletes.NewAthlete(
            athletes.AthleteNames(
                self.given_name_ar, self.family_name_ar, self.given_name_en, self.family_name_en
            ),
            athletes.AthleteGender(self.gender),
            self.birth_date,
            self.governorate,
        )


class MatchIn(BaseModel):
    """Exactly one: an existing athlete, or the details of a new one."""

    model_config = ConfigDict(extra="forbid")

    athlete_id: UUID | None = None
    new_athlete: NewAthleteIn | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> "MatchIn":
        if (self.athlete_id is None) == (self.new_athlete is None):
            raise ValueError("give either athlete_id or new_athlete")
        return self


class StagedEditIn(BaseModel):
    """The fields to fix; those left out stay as they are. The athlete is changed by matching."""

    model_config = ConfigDict(extra="forbid")

    source_url: str | None = Field(default=None, max_length=2000)
    competition_name_en: str | None = Field(default=None, max_length=300)
    competition_name_ar: str | None = Field(default=None, max_length=300)
    competition_level: CompetitionLevel | None = None
    event_date: date | None = None
    discipline: str | None = Field(default=None, examples=["singles"])
    category: str | None = Field(default=None, examples=["senior_women"])
    round: EventRound | None = None
    rank: int | None = Field(default=None, ge=1)
    payload: dict[str, Any] | None = None

    def to_domain(self) -> StagedEdit:
        return StagedEdit(
            source_url=self.source_url,
            competition_name_en=self.competition_name_en,
            competition_name_ar=self.competition_name_ar,
            competition_level=self.competition_level,
            event_date=self.event_date,
            discipline_key=self.discipline,
            category_key=self.category,
            round=self.round,
            rank=self.rank,
            payload=self.payload,
        )


class EntryIn(BaseModel):
    """One result typed by hand: the sport, and the same fields as a row of its CSV template
    (``/console/templates/{sport}.csv``; API contracts, "CSV import format"), as strings."""

    model_config = ConfigDict(extra="forbid")

    sport: str = Field(examples=["squash"])
    row: dict[str, str] = Field(
        examples=[
            {
                "source_url": "https://egsquash.example/2026/nationals",
                "competition_name_en": "National Championships 2026",
                "event_date": "2026-10-14",
                "discipline": "singles",
                "category": "senior_women",
                "rank": "1",
                "athlete_name_en": "Nour Samy",
                "placement_round": "W",
                "matches_won": "5",
            }
        ]
    )


class RejectIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class PublicationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    staged_result_ids: list[UUID] = Field(min_length=1, max_length=curation.MAX_PUBLICATION)


class BulkScopeIn(BaseModel):
    """Which pending rows a bulk action covers; nothing given means the whole queue."""

    model_config = ConfigDict(extra="forbid")

    batch: UUID | None = None
    sport: str | None = Field(default=None, examples=["squash"])
    athlete_external_id: str | None = Field(default=None, examples=["enwiki:Mostafa_Asal"])

    def to_filter(self) -> StagedFilter:
        return StagedFilter(
            batch_id=self.batch, sport_key=self.sport, athlete_external_id=self.athlete_external_id
        )


class SourceAthleteOut(BaseModel):
    key: str = Field(description="The source ID, or the name as written when there is none")
    external_id: str | None
    name_en: str | None
    name_ar: str | None
    rows: int
    unmatched: int
    athlete_id: UUID | None

    @classmethod
    def of(cls, group: SourceGroup) -> "SourceAthleteOut":
        return cls(
            key=group.key,
            external_id=group.external_id,
            name_en=group.name_en,
            name_ar=group.name_ar,
            rows=group.rows,
            unmatched=group.unmatched,
            athlete_id=group.athlete_id,
        )


class SkippedSourceAthlete(BaseModel):
    external_id: str
    reason: str


class SourceMatchOut(BaseModel):
    athletes_created: int
    athletes_linked: int = Field(description="Already on the platform under that source ID")
    rows_matched: int
    skipped: list[SkippedSourceAthlete] = Field(description="Left for a person, with why")

    @classmethod
    def of(cls, outcome: BulkMatchOutcome) -> "SourceMatchOut":
        return cls(
            athletes_created=outcome.athletes_created,
            athletes_linked=outcome.athletes_linked,
            rows_matched=outcome.rows_matched,
            skipped=[SkippedSourceAthlete(external_id=i, reason=r) for i, r in outcome.skipped],
        )


class NameAthleteOut(BaseModel):
    key: str = Field(description="Choose the group by this key; it stays while its rows do")
    sport: str
    name_en: str | None
    name_ar: str | None
    rows: int
    competitions: int
    first_date: date | None
    last_date: date | None
    gender: str | None = Field(description="From the rows' categories; null when they disagree")
    blocked: str | None = Field(description="Why it can't be created in bulk; null when it can")

    @classmethod
    def of(cls, group: NameGroup) -> "NameAthleteOut":
        return cls(
            key=group.key,
            sport=group.sport_key,
            name_en=group.name_en,
            name_ar=group.name_ar,
            rows=group.rows,
            competitions=group.competitions,
            first_date=group.first_date,
            last_date=group.last_date,
            gender=group.gender,
            blocked=group.blocked,
        )


class NameMatchIn(BaseModel):
    """The name groups the curator decided are one person each, within the scope."""

    model_config = ConfigDict(extra="forbid")

    batch: UUID | None = None
    sport: str | None = Field(default=None, examples=["squash"])
    keys: list[str] = Field(min_length=1, max_length=500)

    def to_filter(self) -> StagedFilter:
        return StagedFilter(batch_id=self.batch, sport_key=self.sport)


class SkippedName(BaseModel):
    name: str
    reason: str


class NameMatchOut(BaseModel):
    athletes_created: int
    rows_matched: int
    skipped: list[SkippedName] = Field(description="Left for a person, with why")

    @classmethod
    def of(cls, outcome: BulkMatchOutcome) -> "NameMatchOut":
        return cls(
            athletes_created=outcome.athletes_created,
            rows_matched=outcome.rows_matched,
            skipped=[SkippedName(name=n, reason=r) for n, r in outcome.skipped],
        )


class ApprovalFailure(BaseModel):
    staged_result_id: UUID
    detail: str


class ApprovalOut(BaseModel):
    verified: int
    published: int
    skipped: dict[SkipReason, int] = Field(description="Rows left for a person, by reason")
    failed: list[ApprovalFailure]
    remaining: int = Field(description="Eligible rows left for the next call")

    @classmethod
    def of(cls, outcome: ApprovalOutcome) -> "ApprovalOut":
        return cls(
            verified=outcome.verified,
            published=outcome.published,
            skipped={SkipReason(reason): count for reason, count in outcome.skipped},
            failed=[ApprovalFailure(staged_result_id=i, detail=d) for i, d in outcome.failed],
            remaining=outcome.remaining,
        )


class MergeIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    into_athlete_id: UUID = Field(description="The athlete who stays")
    reason: str = Field(min_length=1, max_length=2000, examples=["same licence, two spellings"])


class MergeOut(BaseModel):
    into_athlete_id: UUID
    results_moved: int = Field(description="Published results republished as the survivor's")
    staged_results_moved: int


class PerformanceOut(BaseModel):
    value: float
    unit: str = Field(examples=["ms", "placement", "points"])
    direction: Literal["higher_is_better", "lower_is_better"]


class ResultOut(BaseModel):
    id: UUID
    event_id: UUID
    athlete_id: UUID
    rank: int | None
    payload: dict[str, Any]
    schema_version: int
    performance: PerformanceOut | None
    status: Literal["published", "superseded", "retracted"]
    supersedes_id: UUID | None = Field(description="The result this one corrects")
    source_document_id: UUID
    published_by: str
    published_at: datetime
    retraction_reason: str | None

    @classmethod
    def of(cls, result: competitions.Result) -> "ResultOut":
        performance = result.performance
        return cls(
            id=result.id,
            event_id=result.event_id,
            athlete_id=result.athlete_id,
            rank=result.rank,
            payload=result.payload,
            schema_version=result.schema_version,
            performance=None
            if performance is None
            else PerformanceOut(
                value=performance.value,
                unit=performance.unit,
                direction=performance.direction.value,
            ),
            status=result.status.value,
            supersedes_id=result.supersedes_id,
            source_document_id=result.source_document_id,
            published_by=result.published_by,
            published_at=result.published_at,
            retraction_reason=result.retraction_reason,
        )


class CorrectionIn(BaseModel):
    """The corrected result in full: send the rank and payload even if only one changes."""

    model_config = ConfigDict(extra="forbid")

    rank: int | None = Field(ge=1, description="null for a result without a placing (DSQ)")
    payload: dict[str, Any]
    source_url: str | None = Field(
        default=None, description="New evidence; leave out to keep the old result's source"
    )
    reason: str = Field(min_length=1, max_length=2000)


class RetractionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class PublishProblem(BaseModel):
    type: str
    title: str
    status: int
    detail: str | None


class PublicationItem(BaseModel):
    staged_result_id: UUID
    status: Literal["published", "failed"]
    result_id: UUID | None = None
    problem: PublishProblem | None = None

    @classmethod
    def of(cls, outcome: PublishOutcome) -> "PublicationItem":
        if outcome.result_id is not None or outcome.error is None:
            return cls(
                staged_result_id=outcome.staged_result_id,
                status="published",
                result_id=outcome.result_id,
            )
        problem = problem_for(outcome.error)
        return cls(
            staged_result_id=outcome.staged_result_id,
            status="failed",
            problem=PublishProblem(
                type=problem.type, title=problem.title, status=problem.status, detail=problem.detail
            ),
        )


class PublicationOut(BaseModel):
    published: int
    failed: int
    items: list[PublicationItem]


# ---------------------------------------------------------------- routes


@router.post(
    "/batches",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Upload a CSV for one sport; the worker stages its rows",
)
async def upload_csv(
    *,
    principal: CurrentPrincipal,
    database: Db,
    plugins: Plugins,
    settings: AppSettings,
    sport: Annotated[str, Form(examples=["squash"])],
    file: Annotated[UploadFile, File(description="UTF-8 CSV with a header row")],
) -> BatchOut:
    content = await file.read(settings.csv_max_bytes + 1)
    with _as_problems():
        async with unit_of_work(database) as uow:
            batch = await curation.receive_csv(
                uow,
                plugins,
                sport_key=sport,
                filename=file.filename,
                content=content,
                principal=principal,
                max_bytes=settings.csv_max_bytes,
            )
    return BatchOut.of(batch)


@router.get("/batches/{batch_id}", summary="A batch's status and row-by-row report")
async def get_batch(principal: CurrentPrincipal, database: Db, batch_id: UUID) -> BatchOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            return BatchOut.of(await curation.get_batch(uow, batch_id, principal))


@router.get("/staged-results", summary="The review queue, oldest first")
async def list_staged_results(
    *,
    principal: CurrentPrincipal,
    database: Db,
    batch: UUID | None = None,
    review_status: ReviewStatus | None = None,
    match_status: MatchStatus | None = None,
    sport: str | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
    cursor: UUID | None = None,
) -> StagedResultPage:
    filters = StagedFilter(batch, review_status, match_status, sport)
    with _as_problems():
        async with unit_of_work(database) as uow:
            page = await curation.list_staged(uow, filters, principal, limit=limit, after=cursor)
    next_cursor = str(page[-1].id) if len(page) == limit else None
    return StagedResultPage(items=[StagedResultOut.of(s) for s in page], next_cursor=next_cursor)


@router.get("/staged-results/{staged_id}", summary="One staged result with its candidates")
async def get_staged_result(
    principal: CurrentPrincipal, database: Db, staged_id: UUID
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            return StagedResultOut.of(await curation.get_staged(uow, staged_id, principal))


@router.post(
    "/staged-results",
    status_code=status.HTTP_201_CREATED,
    summary="Enter one result by hand; refused with every problem if it breaks the sport's rules",
)
async def enter_result(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, body: EntryIn
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            staged = await curation.enter_result(
                uow, plugins, sport_key=body.sport, row=body.row, principal=principal
            )
    return StagedResultOut.of(staged)


@router.patch(
    "/staged-results/{staged_id}",
    summary="Fix a pending staged result's event or result fields; its problems are found again",
)
async def edit_staged_result(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, staged_id: UUID, body: StagedEditIn
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            staged = await curation.edit_staged(
                uow, plugins, staged_id, body.to_domain(), principal
            )
    return StagedResultOut.of(staged)


@router.post(
    "/staged-results/{staged_id}/match",
    summary="Confirm an existing athlete, or create a new one, for the staged result",
)
async def match_staged_result(
    principal: CurrentPrincipal, database: Db, staged_id: UUID, body: MatchIn
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            if body.athlete_id is not None:
                staged = await curation.confirm_athlete(uow, staged_id, body.athlete_id, principal)
            else:
                assert body.new_athlete is not None  # noqa: S101  (the model allows nothing else)
                staged = await curation.create_athlete_for(
                    uow, staged_id, body.new_athlete.to_domain(), principal
                )
    return StagedResultOut.of(staged)


@router.post(
    "/staged-results/{staged_id}/verify",
    summary="Mark verified (editors; never the person who entered it)",
)
async def verify_staged_result(
    principal: CurrentPrincipal, database: Db, staged_id: UUID
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            return StagedResultOut.of(await curation.verify(uow, staged_id, principal))


@router.post("/staged-results/{staged_id}/reject", summary="Reject with a reason (editors)")
async def reject_staged_result(
    principal: CurrentPrincipal, database: Db, staged_id: UUID, body: RejectIn
) -> StagedResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            return StagedResultOut.of(await curation.reject(uow, staged_id, body.reason, principal))


@router.post(
    "/publications",
    summary="Publish verified staged results (editors); each in its own transaction",
)
async def publish(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, body: PublicationIn
) -> PublicationOut:
    with _as_problems():
        outcomes = await curation.publish(database, plugins, body.staged_result_ids, principal)
    items = [PublicationItem.of(o) for o in outcomes]
    published = sum(item.status == "published" for item in items)
    return PublicationOut(published=published, failed=len(items) - published, items=items)


@router.get(
    "/source-athletes",
    summary="Pending rows grouped by source athlete, the largest group first",
)
async def list_source_athletes(
    *,
    principal: CurrentPrincipal,
    database: Db,
    batch: UUID | None = None,
    sport: str | None = None,
) -> list[SourceAthleteOut]:
    filters = StagedFilter(batch_id=batch, sport_key=sport)
    with _as_problems():
        async with unit_of_work(database) as uow:
            groups = await curation.source_groups(uow, filters, principal)
    return [SourceAthleteOut.of(g) for g in groups]


@router.post(
    "/source-athletes/matches",
    summary="Create or link an athlete for every waiting source ID; each in its own transaction",
)
async def match_source_athletes(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, body: BulkScopeIn
) -> SourceMatchOut:
    with _as_problems():
        outcome = await curation.create_athletes_from_source_ids(
            database, plugins, body.to_filter(), principal
        )
    return SourceMatchOut.of(outcome)


@router.get(
    "/name-athletes",
    summary="Pending rows without a source ID, grouped by the name as written, largest first",
)
async def list_name_athletes(
    *,
    principal: CurrentPrincipal,
    database: Db,
    plugins: Plugins,
    batch: UUID | None = None,
    sport: str | None = None,
) -> list[NameAthleteOut]:
    filters = StagedFilter(batch_id=batch, sport_key=sport)
    with _as_problems():
        groups = await curation.name_groups(database, plugins, filters, principal)
    return [NameAthleteOut.of(g) for g in groups]


@router.post(
    "/name-athletes/matches",
    summary=(
        "Create one athlete for each chosen name group and match its rows (curators decide; "
        "names never match on their own); each group in its own transaction"
    ),
)
async def match_name_athletes(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, body: NameMatchIn
) -> NameMatchOut:
    with _as_problems():
        outcome = await curation.create_athletes_from_names(
            database, plugins, body.to_filter(), body.keys, principal
        )
    return NameMatchOut.of(outcome)


@router.post(
    "/approvals",
    summary=(
        "Verify and publish every row this editor may (editors; never their own entries), "
        f"up to {curation.MAX_APPROVAL} per call"
    ),
)
async def approve_all(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, body: BulkScopeIn
) -> ApprovalOut:
    with _as_problems():
        outcome = await curation.approve_all(database, plugins, body.to_filter(), principal)
    return ApprovalOut.of(outcome)


@router.post(
    "/athletes/{athlete_id}/merge",
    summary="Merge this athlete into another, who stays (editors); its address redirects",
)
async def merge_athlete(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, athlete_id: UUID, body: MergeIn
) -> MergeOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            outcome = await curation.merge_athletes(
                uow,
                plugins,
                athlete_id,
                body.into_athlete_id,
                reason=body.reason,
                principal=principal,
            )
    return MergeOut(
        into_athlete_id=outcome.into_athlete_id,
        results_moved=outcome.results_moved,
        staged_results_moved=outcome.staged_moved,
    )


@router.post(
    "/results/{result_id}/corrections",
    status_code=status.HTTP_201_CREATED,
    summary="Publish a corrected result superseding this one (editors)",
)
async def correct_result(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, result_id: UUID, body: CorrectionIn
) -> ResultOut:
    correction = competitions.ResultCorrection(body.rank, body.payload, body.source_url)
    with _as_problems():
        async with unit_of_work(database) as uow:
            corrected = await curation.correct_result(
                uow,
                plugins,
                result_id,
                correction=correction,
                reason=body.reason,
                principal=principal,
            )
    return ResultOut.of(corrected)


@router.post("/results/{result_id}/retraction", summary="Retract a published result (editors)")
async def retract_result(
    principal: CurrentPrincipal, database: Db, plugins: Plugins, result_id: UUID, body: RetractionIn
) -> ResultOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            retracted = await curation.retract_result(
                uow, plugins, result_id, body.reason, principal
            )
    return ResultOut.of(retracted)


# ---------------------------------------------------------------- the audit log (US-14)


class AuditEntryOut(BaseModel):
    id: int
    at: datetime
    actor: dict[str, Any] = Field(description="{type, id, role}")
    action: str = Field(examples=["staged_result.verified"])
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class AuditPage(BaseModel):
    items: list[AuditEntryOut]
    next_cursor: str | None = Field(
        description="Pass as ?cursor= for older entries; null at the end"
    )


@router.get("/audit", summary="The audit log, newest first (editors)")
async def read_audit(
    *,
    principal: CurrentPrincipal,
    database: Db,
    entity_type: str | None = None,
    entity_id: str | None = None,
    actor: Annotated[str | None, Query(description="An actor's id")] = None,
    since: datetime | None = None,
    until: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_PAGE)] = DEFAULT_PAGE,
    cursor: Annotated[int | None, Query(ge=1)] = None,
) -> AuditPage:
    filters = AuditFilter(entity_type, entity_id, actor, since, until)
    with _as_problems():
        async with unit_of_work(database) as uow:
            entries = await curation.read_audit(uow, filters, principal, limit=limit, before=cursor)
    items = [
        AuditEntryOut(
            id=e.id,
            at=e.at,
            actor=dict(e.actor),
            action=e.action,
            entity_type=e.entity_type,
            entity_id=e.entity_id,
            before=dict(e.before) if e.before is not None else None,
            after=dict(e.after) if e.after is not None else None,
        )
        for e in entries
    ]
    next_cursor = str(entries[-1].id) if len(entries) == limit else None
    return AuditPage(items=items, next_cursor=next_cursor)


# ---------------------------------------------------------------- editing athletes


class AliasIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200, examples=["Moustafa Assal"])
    lang: Literal["ar", "en"]


class AthleteEditIn(BaseModel):
    """The details to change; those left out stay as they are, and ``null`` clears an optional
    one (``birth_date``, ``governorate``). Names change as a set: give all four or none."""

    model_config = ConfigDict(extra="forbid")

    given_name_ar: str | None = None
    family_name_ar: str | None = None
    given_name_en: str | None = None
    family_name_en: str | None = None
    gender: Literal["m", "f"] | None = None
    birth_date: date | None = None
    governorate: str | None = Field(default=None, examples=["alexandria"])
    add_aliases: list[AliasIn] = Field(default_factory=list, max_length=20)

    def to_domain(self) -> athletes.AthleteChanges:
        given = self.model_fields_set
        names_given = given & {"given_name_ar", "family_name_ar", "given_name_en", "family_name_en"}
        return athletes.AthleteChanges(
            names=athletes.AthleteNames(
                self.given_name_ar, self.family_name_ar, self.given_name_en, self.family_name_en
            )
            if names_given
            else athletes.KEEP,
            gender=athletes.AthleteGender(self.gender) if self.gender else athletes.KEEP,
            birth_date=self.birth_date if "birth_date" in given else athletes.KEEP,
            governorate=self.governorate if "governorate" in given else athletes.KEEP,
        )


class AthleteOut(BaseModel):
    id: UUID
    slug: str
    name_ar: str | None
    name_en: str | None
    gender: str
    birth_date: date | None
    governorate: str | None
    status: str


@router.patch(
    "/athletes/{athlete_id}",
    summary="Correct an athlete's names or details, or add names they are known by",
)
async def edit_athlete(
    principal: CurrentPrincipal, database: Db, athlete_id: UUID, body: AthleteEditIn
) -> AthleteOut:
    with _as_problems():
        async with unit_of_work(database) as uow:
            found = await curation.edit_athlete(
                uow,
                athlete_id,
                body.to_domain(),
                aliases=[(a.name, athletes.NameLang(a.lang)) for a in body.add_aliases],
                principal=principal,
            )
    return AthleteOut(
        id=found.id,
        slug=found.slug,
        name_ar=found.names.full_ar,
        name_en=found.names.full_en,
        gender=found.gender.value,
        birth_date=found.birth_date,
        governorate=found.governorate,
        status=found.status.value,
    )
