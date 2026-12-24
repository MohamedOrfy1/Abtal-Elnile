"""The curation module's public interface: import a CSV or an adapter run, match athletes, verify,
reject, publish.

Permissions are checked here, so HTTP, scripts and tests all meet the same rules: curators import
and match; editors also verify, reject and publish; nobody verifies their own entry. Every action
is written to the audit log in the same transaction as the change it records (FR-16), and every
state change other modules care about records its event there too.
"""

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from enum import StrEnum
from typing import Any
from uuid import UUID

import structlog

from abtal.modules.athletes import service as athletes
from abtal.modules.competitions import service as competitions
from abtal.modules.curation import repository as repo
from abtal.modules.curation.domain import (
    CSV_SOURCE_KEY,
    MANUAL_SOURCE_KEY,
    POSSIBLE_MATCH,
    ApprovalOutcome,
    AthleteFields,
    AuditEntry,
    AuditFilter,
    Batch,
    BatchKind,
    BatchNotFoundError,
    BatchStatus,
    BulkMatchOutcome,
    BulkSkipError,
    Candidate,
    CurationError,
    InvalidEntryError,
    InvalidInputError,
    InvalidTransitionError,
    MatchStatus,
    MergeOutcome,
    NameGroup,
    NotAllowedError,
    NotReadyError,
    PublishOutcome,
    ReviewStatus,
    RowDraft,
    SelfVerificationError,
    SkippedRow,
    SkipReason,
    SourceGroup,
    SourceRun,
    StagedEdit,
    StagedFilter,
    StagedResult,
    StagedResultNotFoundError,
    adapter_subject,
    approval_skip_reason,
    check_can_edit,
    check_can_match,
    check_can_publish,
    check_can_reject,
    check_can_verify,
    compare_birth_dates,
    csv_template,
    draft_row,
    draft_rows,
    draft_source_item,
    edited,
    external_key,
    match_score,
    name_group_key,
    read_csv,
    source_item_problem,
    split_external_id,
    split_name,
)
from abtal.platform.auth import Principal, Role
from abtal.platform.db import Database
from abtal.platform.events import Actor, new_event
from abtal.platform.ids import new_id
from abtal.platform.unit_of_work import UnitOfWork, unit_of_work
from abtal.sports.contracts import SportPlugin, StagedMatchIn
from abtal.sports.registry import PluginRegistry, UnknownPluginError

__all__ = [
    "BATCH_COMPLETED",
    "BATCH_UPLOADED",
    "MAX_APPROVAL",
    "MAX_PUBLICATION",
    "ApprovalOutcome",
    "AthleteFields",
    "AuditEntry",
    "AuditFilter",
    "Batch",
    "BatchKind",
    "BatchNotFoundError",
    "BatchStatus",
    "BulkMatchOutcome",
    "Candidate",
    "CurationError",
    "InvalidEntryError",
    "InvalidInputError",
    "InvalidTransitionError",
    "MatchStatus",
    "MergeOutcome",
    "NameGroup",
    "NotAllowedError",
    "NotReadyError",
    "PublishOutcome",
    "ReviewStatus",
    "SelfVerificationError",
    "SkipReason",
    "SkippedRow",
    "SourceGroup",
    "SourceRun",
    "StagedEdit",
    "StagedFilter",
    "StagedResult",
    "StagedResultNotFoundError",
    "approve_all",
    "confirm_athlete",
    "correct_result",
    "create_athlete_for",
    "create_athletes_from_names",
    "create_athletes_from_source_ids",
    "edit_athlete",
    "edit_staged",
    "enter_result",
    "get_batch",
    "get_staged",
    "list_staged",
    "merge_athletes",
    "name_groups",
    "publish",
    "read_audit",
    "receive_csv",
    "reject",
    "retract_result",
    "source_groups",
    "sport_template",
    "stage_batch",
    "stage_source_run",
    "suggest_athletes",
    "verify",
]

BATCH_UPLOADED = "ingestion.batch_uploaded.v1"
BATCH_COMPLETED = "ingestion.batch_completed.v1"
STAGER = Actor.system("csv_import")
MAX_PUBLICATION = 100  # staged results per publication request
MAX_APPROVAL = 300  # rows one "approve all" call verifies and publishes; the rest wait for the next

# What can stop one staged result from publishing without stopping the others.
PUBLISH_ERRORS = (
    CurationError,
    competitions.CompetitionsError,
    athletes.AthletesError,
    UnknownPluginError,
)

logger = structlog.get_logger(__name__)


# ---------------------------------------------------------------- CSV import


async def receive_csv(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    *,
    sport_key: str,
    filename: str | None,
    content: bytes,
    principal: Principal,
    max_bytes: int,
) -> Batch:
    """Store an uploaded CSV and ask the worker to stage it (``ingestion.batch_uploaded.v1``).

    A file the worker could never read (too big, not UTF-8, required columns missing) is refused
    now, so the curator hears at once; problems in single rows show up in the batch report.
    """
    actor = _require(principal, Role.CURATOR)
    if sport_key not in plugins.sports:
        raise InvalidInputError(
            "sport", f"no sport {sport_key!r}; installed: {sorted(plugins.sports)}"
        )
    if len(content) > max_bytes:
        raise InvalidInputError("file", f"is larger than {max_bytes:,} bytes")
    read_csv(content)
    batch = Batch(
        id=new_id(),
        kind=BatchKind.CSV,
        source_key=CSV_SOURCE_KEY,
        sport_key=sport_key,
        filename=filename,
        started_by=principal.subject,
        status=BatchStatus.RECEIVED,
    )
    content_hash = hashlib.sha256(content).hexdigest()
    await repo.insert_batch(uow.session, batch, content=content, content_hash=content_hash)
    payload = {"batch_id": str(batch.id), "source_key": batch.source_key, "sport_key": sport_key}
    await uow.record_event(new_event(BATCH_UPLOADED, payload, actor), aggregate_id=batch.id)
    await _audit(
        uow,
        actor=actor,
        action="ingestion_batch.created",
        entity_type="ingestion_batch",
        entity_id=batch.id,
        before=None,
        after={"sport_key": sport_key, "filename": filename, "content_hash": content_hash},
    )
    return batch


async def enter_result(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    *,
    sport_key: str,
    row: Mapping[str, str],
    principal: Principal,
) -> StagedResult:
    """A curator enters one result by hand (US-10): the same fields as a CSV row, checked by the
    same rules, but refused with every problem when it breaks one, since whoever typed it is there
    to fix it. It is staged like any other row, with match suggestions, entered by the curator,
    so another editor must verify it. Its batch (kind ``manual``) holds that one row."""
    actor = _require(principal, Role.CURATOR)
    try:
        sport = plugins.sport(sport_key)
    except UnknownPluginError:
        raise InvalidInputError(
            "sport", f"no sport {sport_key!r}; installed: {sorted(plugins.sports)}"
        ) from None
    entry_id = new_id()
    draft = draft_row(1, {**row, "source_ref": str(entry_id)}, sport)
    if draft.issues:
        raise InvalidEntryError(draft.issues)
    batch = Batch(
        id=new_id(),
        kind=BatchKind.MANUAL,
        source_key=MANUAL_SOURCE_KEY,
        sport_key=sport.key,
        filename=None,
        started_by=principal.subject,
        status=BatchStatus.RECEIVED,
    )
    await repo.insert_batch(uow.session, batch, content=None, content_hash=None)
    staged = _staged_from(
        batch,
        draft,
        f"{MANUAL_SOURCE_KEY}:{sport.key}:{entry_id}",
        await suggest_athletes(uow, draft.athlete),
    )
    await repo.stage(uow.session, staged)
    finished = replace(batch, status=BatchStatus.STAGED, row_count=1, staged_count=1)
    await repo.finish_batch(uow.session, finished)
    payload = {"batch_id": str(batch.id), "source_key": MANUAL_SOURCE_KEY, "staged": 1, "failed": 0}
    await uow.record_event(new_event(BATCH_COMPLETED, payload, actor), aggregate_id=batch.id)
    await _audit(
        uow,
        actor=actor,
        action="staged_result.entered",
        entity_type="staged_result",
        entity_id=staged.id,
        before=None,
        after={"sport_key": sport.key, "row": dict(row)},
    )
    return staged


async def stage_batch(uow: UnitOfWork, plugins: PluginRegistry, batch_id: UUID) -> Batch:
    """Stage every row of an uploaded batch, with match suggestions (the worker runs this).

    Safe to run again: a batch that isn't waiting is left as it is, and a row staged before (same
    source_ref) counts as a duplicate. Records ``ingestion.batch_completed.v1``.
    """
    batch = await repo.get_batch(uow.session, batch_id, for_update=True)
    if batch is None:
        raise BatchNotFoundError(f"no batch {batch_id}")
    if batch.status is not BatchStatus.RECEIVED:
        return batch
    try:
        sport = plugins.sport(batch.sport_key)
        _, rows = read_csv(await repo.batch_content(uow.session, batch_id) or b"")
    except (UnknownPluginError, InvalidInputError) as exc:
        finished = replace(batch, status=BatchStatus.FAILED, error=str(exc))
    else:
        finished = await _stage_rows(uow, batch, sport, rows)
    await repo.finish_batch(uow.session, finished)
    payload = {
        "batch_id": str(batch.id),
        "source_key": batch.source_key,
        "staged": finished.staged_count,
        "failed": finished.invalid_count,
    }
    await uow.record_event(new_event(BATCH_COMPLETED, payload, STAGER), aggregate_id=batch.id)
    logger.info(
        "curation.batch_staged",
        batch_id=str(batch.id),
        status=finished.status.value,
        rows=finished.row_count,
        staged=finished.staged_count,
        invalid=finished.invalid_count,
        duplicates=finished.duplicate_count,
    )
    return finished


async def _stage_rows(
    uow: UnitOfWork, batch: Batch, sport: SportPlugin, rows: Sequence[dict[str, str]]
) -> Batch:
    drafts, skipped = draft_rows(rows, sport)
    matcher = _Matcher(uow)
    staged = invalid = duplicates = 0
    for draft in drafts:
        item = _staged_from(
            batch,
            draft,
            external_key(batch.sport_key, draft.source_ref),
            await matcher.match(draft.athlete),
        )
        if await repo.stage(uow.session, item):
            staged += 1
            invalid += bool(draft.issues)
        else:
            duplicates += 1
    return replace(
        batch,
        status=BatchStatus.STAGED,
        row_count=len(rows),
        staged_count=staged,
        invalid_count=invalid + len(skipped),
        duplicate_count=duplicates,
        skipped=tuple(skipped),
    )


def _staged_from(
    batch: Batch,
    draft: RowDraft,
    key: str,
    match: "MatchOutcome",
    source_document_id: UUID | None = None,
) -> StagedResult:
    match_status, athlete_id, candidates = match
    return StagedResult(
        id=new_id(),
        batch_id=batch.id,
        external_key=key,
        row_number=draft.row_number,
        sport_key=batch.sport_key,
        source_url=draft.source_url,
        competition_name_en=draft.competition_name_en,
        competition_name_ar=draft.competition_name_ar,
        competition_level=draft.competition_level,
        event_date=draft.event_date,
        discipline_key=draft.discipline_key,
        category_key=draft.category_key,
        round=draft.round,
        athlete=draft.athlete,
        rank=draft.rank,
        payload=draft.payload,
        schema_version=draft.schema_version,
        validation_errors=draft.issues,
        match_status=match_status,
        athlete_id=athlete_id,
        review_status=ReviewStatus.PENDING,
        entered_by=batch.started_by,  # the uploader or the adapter: never its verifier
        verified_by=None,
        rejection_reason=None,
        result_id=None,
        candidates=candidates,
        source_document_id=source_document_id,
    )


# ---------------------------------------------------------------- source adapters


async def stage_source_run(uow: UnitOfWork, plugins: PluginRegistry, run: SourceRun) -> Batch:
    """Stage what one adapter run fetched (the adapter runner calls this; ADR-007).

    One batch per run. Each page becomes a source document pointing at its stored copy, and each
    result read from it is checked and matched like a CSV row, entered by the adapter rather than a
    person, so any editor may verify it. Safe to repeat: an item staged before (same external key)
    counts as a duplicate. A run whose every page failed is a failed batch. Records
    ``ingestion.batch_completed.v1``.
    """
    source = plugins.source(run.source_key)
    sport = plugins.sport(source.sport_key)
    batch = Batch(
        id=new_id(),
        kind=BatchKind.ADAPTER,
        source_key=source.key,
        sport_key=sport.key,
        filename=None,
        started_by=adapter_subject(source.key),
        status=BatchStatus.RECEIVED,
    )
    actor = Actor.system(batch.started_by)
    await repo.insert_batch(uow.session, batch, content=None, content_hash=None)
    await _audit(
        uow,
        actor=actor,
        action="ingestion_batch.created",
        entity_type="ingestion_batch",
        entity_id=batch.id,
        before=None,
        after={
            "source_key": source.key,
            "sport_key": sport.key,
            "pages": [page.url for page in run.pages],
            "failures": list(run.failures),
        },
    )

    matcher = _Matcher(uow)
    position = staged = invalid = duplicates = 0
    skipped: list[SkippedRow] = []
    for page in run.pages:
        document_id = await competitions.record_snapshot(
            uow,
            competitions.SourceSnapshot(
                page.url, page.snapshot_key, page.content_hash, page.fetched_at
            ),
        )
        for found in page.items:
            position += 1
            problem = source_item_problem(source.key, found)
            if problem is not None or isinstance(found, StagedMatchIn):
                skipped.append(SkippedRow(position, (problem,) if problem else ()))
                continue
            draft = draft_source_item(position, found, sport)
            item = _staged_from(
                batch, draft, found.external_key, await matcher.match(draft.athlete), document_id
            )
            if await repo.stage(uow.session, item):
                staged += 1
                invalid += bool(draft.issues)
            else:
                duplicates += 1

    finished = replace(
        batch,
        status=BatchStatus.FAILED if run.failures and not run.pages else BatchStatus.STAGED,
        row_count=position,
        staged_count=staged,
        invalid_count=invalid + len(skipped),
        duplicate_count=duplicates,
        skipped=tuple(skipped),
        error="; ".join(run.failures) or None,
    )
    await repo.finish_batch(uow.session, finished)
    payload = {
        "batch_id": str(batch.id),
        "source_key": source.key,
        "staged": finished.staged_count,
        "failed": finished.invalid_count,
    }
    await uow.record_event(new_event(BATCH_COMPLETED, payload, actor), aggregate_id=batch.id)
    logger.info(
        "curation.source_run_staged",
        batch_id=str(batch.id),
        source=source.key,
        status=finished.status.value,
        pages=len(run.pages),
        failures=len(run.failures),
        items=position,
        staged=staged,
        invalid=finished.invalid_count,
        duplicates=duplicates,
    )
    return finished


type MatchOutcome = tuple[MatchStatus, UUID | None, tuple[Candidate, ...]]


class _Matcher:
    """Match suggestions, remembered per batch: a results sheet names the same athlete often."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow
        self._seen: dict[AthleteFields, MatchOutcome] = {}

    async def match(self, athlete: AthleteFields) -> MatchOutcome:
        if athlete not in self._seen:
            self._seen[athlete] = await suggest_athletes(self._uow, athlete)
        return self._seen[athlete]


async def suggest_athletes(uow: UnitOfWork, athlete: AthleteFields) -> MatchOutcome:
    """Who this athlete might be (domain model: "Athlete matching").

    A source ID already linked to an athlete confirms the match. Otherwise every athlete whose
    names look alike (in Arabic or English) is scored with the date of birth; those scoring at least
    0.6 are suggested, best first. Names alone never confirm.
    """
    if athlete.external_id:
        source, ident = split_external_id(athlete.external_id)
        owner = await athletes.athlete_by_external_id(uow, source, ident)
        if owner is not None:
            linked = Candidate(owner, 1.0, (f"linked to {athlete.external_id}",))
            return MatchStatus.CONFIRMED, owner, (linked,)

    similarity: dict[UUID, tuple[float, str]] = {}
    for name in athlete.names():
        for found in await athletes.similar_athletes(uow, name):
            if found.score > similarity.get(found.athlete_id, (0.0, ""))[0]:
                similarity[found.athlete_id] = (found.score, name)

    candidates = []
    for athlete_id, (name_similarity, name) in similarity.items():
        known = await athletes.get_athlete(uow, athlete_id)
        if known.status is athletes.AthleteStatus.MERGED:
            continue
        birth = compare_birth_dates(athlete.birth_date, known.birth_date)
        score = match_score(name_similarity, birth)
        if score >= POSSIBLE_MATCH:
            reasons = (f"name {name_similarity:.2f} like {name!r}", f"birth date {birth.value}")
            candidates.append(Candidate(athlete_id, score, reasons))
    candidates.sort(key=lambda c: (-c.score, str(c.athlete_id)))
    status = MatchStatus.SUGGESTED if candidates else MatchStatus.UNMATCHED
    return status, None, tuple(candidates)


# ---------------------------------------------------------------- reviewing


async def confirm_athlete(
    uow: UnitOfWork, staged_id: UUID, athlete_id: UUID, principal: Principal
) -> StagedResult:
    """The staged result is this existing athlete's."""
    actor = _require(principal, Role.CURATOR)
    staged = await _locked(uow, staged_id)
    check_can_match(staged)
    athlete = await athletes.get_athlete(uow, athlete_id)
    if athlete.status is athletes.AthleteStatus.MERGED:
        raise athletes.AthleteMergedError(
            f"athlete {athlete_id} was merged into {athlete.merged_into_id}"
        )
    matched = replace(staged, match_status=MatchStatus.CONFIRMED, athlete_id=athlete.id)
    await _remember_source_identity(uow, matched, actor)
    saved = await _save(uow, staged, matched, "staged_result.matched", actor)
    await _match_siblings(uow, saved, actor)
    return saved


async def create_athlete_for(
    uow: UnitOfWork, staged_id: UUID, new: athletes.NewAthlete, principal: Principal
) -> StagedResult:
    """The staged result is a new athlete's: register them and match the row to them."""
    actor = _require(principal, Role.CURATOR)
    staged = await _locked(uow, staged_id)
    check_can_match(staged)
    created = await athletes.register_athlete(uow, new, actor)
    matched = replace(staged, match_status=MatchStatus.NEW, athlete_id=created.id)
    await _remember_source_identity(uow, matched, actor)
    saved = await _save(uow, staged, matched, "staged_result.matched", actor)
    await _match_siblings(uow, saved, actor)
    return saved


async def edit_staged(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    staged_id: UUID,
    edit: StagedEdit,
    principal: Principal,
) -> StagedResult:
    """A curator fixes a pending row before review (US-11): the fields given change, the row's
    problems are found again, and the curator joins its editors, so they can't verify it."""
    actor = _require(principal, Role.CURATOR)
    staged = await _locked(uow, staged_id)
    check_can_edit(staged)
    updated = edited(staged, edit, plugins.sport(staged.sport_key), principal.subject)
    await repo.save_details(uow.session, updated)
    changed = edit.changes()
    await _audit(
        uow,
        actor=actor,
        action="staged_result.edited",
        entity_type="staged_result",
        entity_id=staged.id,
        before={name: _jsonable(getattr(staged, name)) for name in changed},
        after={
            **{name: _jsonable(value) for name, value in changed.items()},
            "problems": len(updated.validation_errors),
        },
    )
    return updated


def _jsonable(value: object) -> object:
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, StrEnum):
        return value.value
    return value


async def verify(uow: UnitOfWork, staged_id: UUID, principal: Principal) -> StagedResult:
    """A second person checked the row against its source: it may be published."""
    actor = _require(principal, Role.EDITOR)
    staged = await _locked(uow, staged_id)
    check_can_verify(staged, principal.subject)
    verified = replace(staged, review_status=ReviewStatus.VERIFIED, verified_by=principal.subject)
    return await _save(uow, staged, verified, "staged_result.verified", actor)


async def reject(
    uow: UnitOfWork, staged_id: UUID, reason: str, principal: Principal
) -> StagedResult:
    actor = _require(principal, Role.EDITOR)
    reason = " ".join(reason.split())
    if not reason:
        raise InvalidInputError("reason", "say why the result is rejected")
    staged = await _locked(uow, staged_id)
    check_can_reject(staged)
    rejected = replace(staged, review_status=ReviewStatus.REJECTED, rejection_reason=reason)
    return await _save(uow, staged, rejected, "staged_result.rejected", actor)


async def publish(
    database: Database,
    plugins: PluginRegistry,
    staged_ids: Sequence[UUID],
    principal: Principal,
) -> list[PublishOutcome]:
    """Publish verified staged results, each in its own transaction (API contracts), so one that
    fails leaves the others published. The outcomes say which is which, in the order asked."""
    actor = _require(principal, Role.EDITOR)
    unique_ids = list(dict.fromkeys(staged_ids))
    if not 1 <= len(unique_ids) <= MAX_PUBLICATION:
        raise InvalidInputError("staged_result_ids", f"give 1 to {MAX_PUBLICATION} IDs")
    outcomes = []
    for staged_id in unique_ids:
        try:
            async with unit_of_work(database) as uow:
                result_id = await _publish_one(uow, plugins, staged_id, actor)
        except PUBLISH_ERRORS as exc:
            logger.info(
                "curation.publish_refused", staged_result_id=str(staged_id), reason=str(exc)
            )
            outcomes.append(PublishOutcome(staged_id, error=exc))
        else:
            outcomes.append(PublishOutcome(staged_id, result_id=result_id))
    return outcomes


async def _publish_one(
    uow: UnitOfWork, plugins: PluginRegistry, staged_id: UUID, actor: Actor
) -> UUID:
    staged = await _locked(uow, staged_id)
    check_can_publish(staged)
    name_en, event_date, discipline, category, athlete_id, source_url = _publishable(staged)
    competition = await competitions.find_or_create_competition(
        uow,
        competitions.NewCompetition(
            sport_key=staged.sport_key,
            name_en=name_en,
            level=staged.competition_level,
            start_date=event_date,
            end_date=event_date,
            name_ar=staged.competition_name_ar,
        ),
        actor,
    )
    event = await competitions.find_or_create_event(
        uow,
        competition.id,
        competitions.NewEvent(
            discipline, category, competitions.Round(staged.round.value), event_date
        ),
        actor,
    )
    result = await competitions.publish_result(
        uow,
        plugins,
        competitions.NewResult(
            event_id=event.id,
            athlete_id=athlete_id,
            rank=staged.rank,
            payload=staged.payload,
            schema_version=staged.schema_version,
            source_url=source_url,
            source_document_id=staged.source_document_id,
        ),
        actor,
    )
    published = replace(staged, review_status=ReviewStatus.PUBLISHED, result_id=result.id)
    await _save(uow, staged, published, "staged_result.published", actor)
    return result.id


def _publishable(staged: StagedResult) -> tuple[str, date, str, str, UUID, str]:
    """The fields a verified row is sure to have (verification refuses rows with problems)."""
    name_en, event_date = staged.competition_name_en, staged.event_date
    discipline, category = staged.discipline_key, staged.category_key
    athlete_id, source_url = staged.athlete_id, staged.source_url
    if (
        name_en is None
        or event_date is None
        or discipline is None
        or category is None
        or athlete_id is None
        or source_url is None
    ):
        raise NotReadyError(f"staged result {staged.id} is missing event or athlete details")
    return name_en, event_date, discipline, category, athlete_id, source_url


# ---------------------------------------------------------------- bulk curation (build step 15d)


async def create_athletes_from_source_ids(
    database: Database, plugins: PluginRegistry, filters: StagedFilter, principal: Principal
) -> BulkMatchOutcome:
    """Give every source athlete still waiting for a match an athlete of their own, from what the
    source wrote, each in its own transaction (US-11 at a source's scale).

    Only rows with a source ID: the ID is what makes the next import match by itself. A source ID
    some athlete already holds matches its rows to that athlete. A source athlete is left for a
    person when the name alone already looks like someone on the platform (creating them might
    make a duplicate), when the name is one word, or when the rows disagree on gender.
    """
    actor = _require(principal, Role.CURATOR)
    async with unit_of_work(database) as uow:
        waiting = await repo.unmatched_with_source(uow.session, filters)
    groups: dict[str, list[StagedResult]] = {}
    for row in waiting:
        groups.setdefault(row.athlete.external_id or "", []).append(row)

    created = linked = matched = 0
    skipped: list[tuple[str, str]] = []
    for external_id, rows in groups.items():
        try:
            async with unit_of_work(database) as uow:
                was_linked, count = await _athlete_for_source_id(
                    uow, plugins, external_id, rows, actor
                )
        except BulkSkipError as reason:
            skipped.append((external_id, str(reason)))
            continue
        except PUBLISH_ERRORS as exc:
            skipped.append((external_id, str(exc)))
            continue
        linked += was_linked
        created += not was_linked
        matched += count
    logger.info(
        "curation.athletes_created_from_source_ids",
        created=created,
        linked=linked,
        rows=matched,
        skipped=len(skipped),
    )
    return BulkMatchOutcome(created, linked, matched, tuple(skipped))


async def _athlete_for_source_id(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    external_id: str,
    rows: Sequence[StagedResult],
    actor: Actor,
) -> tuple[bool, int]:
    """Match one source athlete's rows: (whether the athlete already existed, rows matched)."""
    first = await _locked(uow, rows[0].id)
    if first.review_status is not ReviewStatus.PENDING or first.athlete_id is not None:
        raise BulkSkipError("someone matched these rows meanwhile")
    source, ident = split_external_id(external_id)
    owner = await athletes.athlete_by_external_id(uow, source, ident)
    if owner is not None:
        matched = replace(first, match_status=MatchStatus.CONFIRMED, athlete_id=owner)
        action = "staged_result.matched_by_source_id"
    else:
        new = _new_athlete(plugins, rows)
        registered = await athletes.register_athlete(uow, new, actor)
        matched = replace(first, match_status=MatchStatus.NEW, athlete_id=registered.id)
        action = "staged_result.matched"
    await _remember_source_identity(uow, matched, actor)
    saved = await _save(uow, first, matched, action, actor)
    return owner is not None, 1 + await _match_siblings(uow, saved, actor)


def _new_athlete(plugins: PluginRegistry, rows: Sequence[StagedResult]) -> athletes.NewAthlete:
    """The athlete as the source wrote them, or ``BulkSkipError`` when a person must decide."""
    if any(row.match_status is MatchStatus.SUGGESTED for row in rows):
        raise BulkSkipError("looks like an athlete already on the platform: match by hand")
    written = rows[0].athlete
    english = split_name(written.name_en)
    arabic = split_name(written.name_ar)
    if english is None and arabic is None:
        raise BulkSkipError("the name is one word: add the athlete by hand")
    genders = {_gender_of(plugins, row) for row in rows}
    if len(genders) != 1 or None in genders:
        raise BulkSkipError("the rows don't say one gender: add the athlete by hand")
    births = {row.athlete.birth_date for row in rows if row.athlete.birth_date}
    if len(births) > 1:
        raise BulkSkipError("the rows give different dates of birth: add the athlete by hand")
    (gender,) = genders
    assert gender is not None  # noqa: S101  (checked above)
    return athletes.NewAthlete(
        names=athletes.AthleteNames(
            given_ar=arabic[0] if arabic else None,
            family_ar=arabic[1] if arabic else None,
            given_en=english[0] if english else None,
            family_en=english[1] if english else None,
        ),
        gender=gender,
        birth_date=next(iter(births), None),
    )


def _gender_of(plugins: PluginRegistry, row: StagedResult) -> athletes.AthleteGender | None:
    """The gender the row's category is for; None for a mixed or unknown category."""
    categories = {c.key: c.gender.value for c in plugins.sport(row.sport_key).categories}
    value = categories.get(row.category_key or "")
    known = {g.value for g in athletes.AthleteGender}
    return athletes.AthleteGender(value) if value in known else None


async def name_groups(
    database: Database, plugins: PluginRegistry, filters: StagedFilter, principal: Principal
) -> list[NameGroup]:
    """Pending rows without a source ID, grouped by sport and the name as written, the largest
    group first: what a curator chooses from for "create athletes from names"."""
    _require(principal, Role.CURATOR)
    async with unit_of_work(database) as uow:
        waiting = await repo.unmatched_without_source(uow.session, _without_source(filters))
        groups = _by_name(waiting)
        found = [await _name_group(uow, plugins, key, rows) for key, rows in groups.items()]
    found.sort(key=lambda g: (-g.rows, g.name_en or g.name_ar or "", g.sport_key))
    return found


async def create_athletes_from_names(
    database: Database,
    plugins: PluginRegistry,
    filters: StagedFilter,
    keys: Sequence[str],
    principal: Principal,
) -> BulkMatchOutcome:
    """Give each name group the curator chose one new athlete and match all its rows to them,
    each group in its own transaction.

    Names alone never match a row by themselves (domain model, "Athlete matching"): here the
    curator decides, group by group, that the rows are one person, and every row is audited under
    them. A group is still left for a person when its name now looks like an athlete on the
    platform, is one word, or its rows disagree on gender or date of birth.
    """
    actor = _require(principal, Role.CURATOR)
    async with unit_of_work(database) as uow:
        waiting = await repo.unmatched_without_source(uow.session, _without_source(filters))
    groups = _by_name(waiting)
    created = matched = 0
    skipped: list[tuple[str, str]] = []
    for key in dict.fromkeys(keys):  # the order chosen, each once
        rows = groups.get(key)
        if not rows:
            skipped.append((key, "no results wait under this name any more"))
            continue
        label = rows[0].athlete.name_en or rows[0].athlete.name_ar or key
        try:
            async with unit_of_work(database) as uow:
                matched += await _athlete_for_name(uow, plugins, rows, actor)
        except BulkSkipError as reason:
            skipped.append((label, str(reason)))
            continue
        except PUBLISH_ERRORS as exc:
            skipped.append((label, str(exc)))
            continue
        created += 1
    logger.info(
        "curation.athletes_created_from_names",
        created=created,
        rows=matched,
        skipped=len(skipped),
    )
    return BulkMatchOutcome(created, 0, matched, tuple(skipped))


def _without_source(filters: StagedFilter) -> StagedFilter:
    return replace(filters, athlete_external_id=None)


def _by_name(rows: Sequence[StagedResult]) -> dict[str, list[StagedResult]]:
    groups: dict[str, list[StagedResult]] = {}
    for row in rows:
        key = name_group_key(row.sport_key, row.athlete.name_en, row.athlete.name_ar)
        groups.setdefault(key, []).append(row)
    return groups


async def _name_group(
    uow: UnitOfWork, plugins: PluginRegistry, key: str, rows: Sequence[StagedResult]
) -> NameGroup:
    genders = {_gender_of(plugins, row) for row in rows}
    days = sorted(row.event_date for row in rows if row.event_date)
    try:
        await _check_creatable(uow, plugins, rows)
        blocked = None
    except BulkSkipError as reason:
        blocked = str(reason)
    (gender,) = genders if len(genders) == 1 else (None,)
    return NameGroup(
        key=key,
        sport_key=rows[0].sport_key,
        name_en=rows[0].athlete.name_en,
        name_ar=rows[0].athlete.name_ar,
        rows=len(rows),
        competitions=len({row.competition_name_en for row in rows}),
        first_date=days[0] if days else None,
        last_date=days[-1] if days else None,
        gender=gender.value if gender else None,
        blocked=blocked,
    )


async def _check_creatable(
    uow: UnitOfWork, plugins: PluginRegistry, rows: Sequence[StagedResult]
) -> athletes.NewAthlete:
    """The athlete these rows describe, or ``BulkSkipError``. The match status was set when the
    rows were staged, so the name is checked again against the athletes on the platform now."""
    new = _new_athlete(plugins, rows)
    _, _, candidates = await suggest_athletes(uow, rows[0].athlete)
    if candidates:
        raise BulkSkipError("looks like an athlete already on the platform: match by hand")
    return new


async def _athlete_for_name(
    uow: UnitOfWork, plugins: PluginRegistry, rows: Sequence[StagedResult], actor: Actor
) -> int:
    """Register the athlete one name group describes and match its rows: how many."""
    locked = [await _locked(uow, row.id) for row in rows]  # oldest first, as everywhere
    if any(
        row.review_status is not ReviewStatus.PENDING
        or row.athlete_id is not None
        or row.athlete.external_id
        for row in locked
    ):
        raise BulkSkipError("someone matched these results meanwhile")
    new = await _check_creatable(uow, plugins, locked)
    registered = await athletes.register_athlete(uow, new, actor)
    first, *others = locked
    created = replace(first, match_status=MatchStatus.NEW, athlete_id=registered.id)
    await _remember_source_identity(uow, created, actor)
    await _save(uow, first, created, "staged_result.matched", actor)
    for row in others:
        same = replace(row, match_status=MatchStatus.CONFIRMED, athlete_id=registered.id)
        await _save(uow, row, same, "staged_result.matched_by_name", actor)
    return len(locked)


async def approve_all(
    database: Database, plugins: PluginRegistry, filters: StagedFilter, principal: Principal
) -> ApprovalOutcome:
    """Verify and publish every row under the filters that an editor could verify and publish one
    by one, each in its own transaction, oldest first, up to ``MAX_APPROVAL`` per call.

    The same rules as one row: never a row this editor entered (four eyes), never one with
    problems or without an athlete; those are counted by reason and left for a person. Each row is
    audited as verified in bulk, then published, so the decision stays traceable to the editor.
    """
    actor = _require(principal, Role.EDITOR)
    async with unit_of_work(database) as uow:
        candidates = await repo.approval_candidates(uow.session, filters)
    reasons: dict[str, int] = {}
    eligible: list[UUID] = []
    for row in candidates:
        reason = approval_skip_reason(row, principal.subject)
        if reason is None:
            eligible.append(row.id)
        else:
            reasons[reason.value] = reasons.get(reason.value, 0) + 1

    verified = published = 0
    failed: list[tuple[UUID, str]] = []
    for staged_id in eligible[:MAX_APPROVAL]:
        try:
            async with unit_of_work(database) as uow:
                was_pending = await _approve_one(uow, plugins, staged_id, principal, actor)
        except PUBLISH_ERRORS as exc:
            logger.info(
                "curation.approve_refused", staged_result_id=str(staged_id), reason=str(exc)
            )
            failed.append((staged_id, str(exc)))
            continue
        verified += was_pending
        published += 1
    outcome = ApprovalOutcome(
        verified=verified,
        published=published,
        skipped=tuple(sorted(reasons.items())),
        failed=tuple(failed),
        remaining=max(0, len(eligible) - MAX_APPROVAL),
    )
    logger.info(
        "curation.approved_in_bulk",
        verified=verified,
        published=published,
        skipped=sum(reasons.values()),
        failed=len(failed),
        remaining=outcome.remaining,
    )
    return outcome


async def _approve_one(
    uow: UnitOfWork, plugins: PluginRegistry, staged_id: UUID, principal: Principal, actor: Actor
) -> bool:
    """Verify (if still pending) and publish one row; True when this call verified it."""
    staged = await _locked(uow, staged_id)
    was_pending = staged.review_status is ReviewStatus.PENDING
    if was_pending:
        check_can_verify(staged, principal.subject)
        verified = replace(
            staged, review_status=ReviewStatus.VERIFIED, verified_by=principal.subject
        )
        await _save(uow, staged, verified, "staged_result.verified_in_bulk", actor)
    await _publish_one(uow, plugins, staged_id, actor)
    return was_pending


async def source_groups(
    uow: UnitOfWork, filters: StagedFilter, principal: Principal
) -> list[SourceGroup]:
    """Pending rows grouped by source athlete, the largest group first."""
    _require(principal, Role.CURATOR)
    return await repo.source_groups(uow.session, filters)


# ---------------------------------------------------------------- corrections and retractions


async def correct_result(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    result_id: UUID,
    *,
    correction: competitions.ResultCorrection,
    reason: str,
    principal: Principal,
) -> competitions.Result:
    """An editor publishes a corrected result in place of a published one (US-15); the old one is
    kept as superseded, and rankings and records follow through ``result.corrected.v1``."""
    actor = _require(principal, Role.EDITOR)
    reason = _reason(reason, "say why the result is corrected")
    corrected = await competitions.correct_result(uow, plugins, result_id, correction, actor)
    old = await competitions.get_result(uow, result_id)
    await _audit(
        uow,
        actor=actor,
        action="result.corrected",
        entity_type="result",
        entity_id=result_id,
        before={
            "status": "published",
            "rank": old.rank if old else None,
            "payload": old.payload if old else None,
        },
        after={
            "status": "superseded",
            "superseded_by": str(corrected.id),
            "rank": corrected.rank,
            "payload": corrected.payload,
            "reason": reason,
        },
    )
    return corrected


async def retract_result(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    result_id: UUID,
    reason: str,
    principal: Principal,
) -> competitions.Result:
    """An editor withdraws a published result for good, saying why."""
    actor = _require(principal, Role.EDITOR)
    reason = _reason(reason, "say why the result is retracted")
    retracted = await competitions.retract_result(uow, plugins, result_id, reason, actor)
    await _audit(
        uow,
        actor=actor,
        action="result.retracted",
        entity_type="result",
        entity_id=result_id,
        before={"status": "published"},
        after={"status": "retracted", "reason": reason},
    )
    return retracted


def _reason(reason: str, missing: str) -> str:
    cleaned = " ".join(reason.split())
    if not cleaned:
        raise InvalidInputError("reason", missing)
    return cleaned


# ---------------------------------------------------------------- merging athletes


async def merge_athletes(
    uow: UnitOfWork,
    plugins: PluginRegistry,
    from_athlete_id: UUID,
    into_athlete_id: UUID,
    *,
    reason: str,
    principal: Principal,
) -> MergeOutcome:
    """An editor folds a duplicate athlete into the one who stays (US-13), in one transaction:
    the athletes module moves IDs, names and affiliations and marks the duplicate merged
    (``athlete.merged.v1``); the competitions module republishes the duplicate's results as the
    survivor's, superseding the old ones (``result.corrected.v1``, so rankings and records
    rebuild); staged results still under review follow. Audited with the reason."""
    actor = _require(principal, Role.EDITOR)
    reason = _reason(reason, "say why these are the same athlete")
    summary = await athletes.merge_athlete(uow, from_athlete_id, into_athlete_id, actor)
    results = await competitions.reassign_results(
        uow, plugins, from_athlete_id, into_athlete_id, actor
    )
    staged = await repo.repoint_staged(uow.session, from_athlete_id, into_athlete_id)
    await _audit(
        uow,
        actor=actor,
        action="athlete.merged",
        entity_type="athlete",
        entity_id=from_athlete_id,
        before={"status": "active"},
        after={
            "status": "merged",
            "merged_into_id": str(into_athlete_id),
            "reason": reason,
            "results": [str(r) for r in results],
            "staged_results": [str(s) for s in staged],
            "external_ids_moved": summary.external_ids_moved,
            "affiliations_moved": summary.affiliations_moved,
            "affiliations_dropped": [str(a) for a in summary.affiliations_dropped],
        },
    )
    logger.info(
        "curation.athletes_merged",
        from_athlete_id=str(from_athlete_id),
        into_athlete_id=str(into_athlete_id),
        results=len(results),
        staged=len(staged),
    )
    return MergeOutcome(into_athlete_id, len(results), len(staged))


# ---------------------------------------------------------------- reading


def sport_template(plugins: PluginRegistry, sport_key: str) -> str:
    """The CSV import template for one sport (raises ``UnknownPluginError`` for an unknown one)."""
    return csv_template(plugins.sport(sport_key))


async def get_batch(uow: UnitOfWork, batch_id: UUID, principal: Principal) -> Batch:
    _require(principal, Role.CURATOR)
    found = await repo.get_batch(uow.session, batch_id)
    if found is None:
        raise BatchNotFoundError(f"no batch {batch_id}")
    return found


async def get_staged(uow: UnitOfWork, staged_id: UUID, principal: Principal) -> StagedResult:
    _require(principal, Role.CURATOR)
    found = await repo.get_staged(uow.session, staged_id)
    if found is None:
        raise StagedResultNotFoundError(f"no staged result {staged_id}")
    return found


async def list_staged(
    uow: UnitOfWork,
    filters: StagedFilter,
    principal: Principal,
    *,
    limit: int,
    after: UUID | None = None,
) -> list[StagedResult]:
    """The review queue, oldest first: up to ``limit`` rows after the ``after`` cursor."""
    _require(principal, Role.CURATOR)
    return await repo.list_staged(uow.session, filters, limit=limit, after=after)


# ---------------------------------------------------------------- helpers


def _require(principal: Principal, role: Role) -> Actor:
    if not principal.has(role):
        raise NotAllowedError(f"this needs the {role.value} role")
    return principal.acting_as(role)


async def _locked(uow: UnitOfWork, staged_id: UUID) -> StagedResult:
    """The staged result, locked until the transaction ends: two reviewers can't both act on
    the same row at once."""
    found = await repo.get_staged(uow.session, staged_id, for_update=True)
    if found is None:
        raise StagedResultNotFoundError(f"no staged result {staged_id}")
    return found


async def _remember_source_identity(uow: UnitOfWork, staged: StagedResult, actor: Actor) -> None:
    """Keep the source's spelling as an alias and link its ID, so the next import of this
    athlete matches straight away."""
    if staged.athlete_id is None:
        return
    for name, lang in (
        (staged.athlete.name_en, athletes.NameLang.EN),
        (staged.athlete.name_ar, athletes.NameLang.AR),
    ):
        if name:
            await athletes.add_alias(
                uow, staged.athlete_id, name, lang=lang, kind=athletes.AliasKind.SOURCE, actor=actor
            )
    if staged.athlete.external_id:
        source, ident = split_external_id(staged.athlete.external_id)
        await athletes.link_external_id(uow, staged.athlete_id, source, ident)


async def _match_siblings(uow: UnitOfWork, matched: StagedResult, actor: Actor) -> int:
    """The same source athlete's other waiting rows belong to the same athlete: the curator's
    decision is the source ID's, as the next import would apply it. Each is audited as matched
    by the same curator, so the decision stays theirs and traceable. Rows without a source ID are
    never matched this way: a name alone is not enough."""
    if matched.athlete_id is None or not matched.athlete.external_id:
        return 0
    siblings = await repo.unmatched_with_external_id(
        uow.session, matched.athlete.external_id, except_id=matched.id
    )
    for sibling in siblings:
        linked = replace(sibling, match_status=MatchStatus.CONFIRMED, athlete_id=matched.athlete_id)
        await _save(uow, sibling, linked, "staged_result.matched_by_source_id", actor)
    if siblings:
        logger.info(
            "curation.siblings_matched",
            external_id=matched.athlete.external_id,
            athlete_id=str(matched.athlete_id),
            count=len(siblings),
        )
    return len(siblings)


async def _save(
    uow: UnitOfWork, before: StagedResult, after: StagedResult, action: str, actor: Actor
) -> StagedResult:
    await repo.save_review(uow.session, after)
    await _audit(
        uow,
        actor=actor,
        action=action,
        entity_type="staged_result",
        entity_id=after.id,
        before=_review_fields(before),
        after=_review_fields(after),
    )
    return after


def _review_fields(staged: StagedResult) -> dict[str, Any]:
    return {
        "review_status": staged.review_status.value,
        "match_status": staged.match_status.value,
        "athlete_id": str(staged.athlete_id) if staged.athlete_id else None,
        "verified_by": staged.verified_by,
        "rejection_reason": staged.rejection_reason,
        "result_id": str(staged.result_id) if staged.result_id else None,
    }


async def _audit(
    uow: UnitOfWork,
    *,
    actor: Actor,
    action: str,
    entity_type: str,
    entity_id: UUID,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    await repo.append_audit(
        uow.session,
        actor=actor.model_dump(mode="json"),
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        before=before,
        after=after,
    )


# ---------------------------------------------------------------- the audit log (US-14)


async def read_audit(
    uow: UnitOfWork,
    filters: AuditFilter,
    principal: Principal,
    *,
    limit: int,
    before: int | None = None,
) -> list[AuditEntry]:
    """Every recorded change, newest first (FR-16): who did what to which record, before and
    after. Editors only: it names curators and shows rejected and unpublished rows."""
    _require(principal, Role.EDITOR)
    if filters.since and filters.until and filters.since >= filters.until:
        raise InvalidInputError("since", "must be before until")
    return await repo.list_audit(uow.session, filters, limit=limit, before=before)


# ---------------------------------------------------------------- editing athletes


async def edit_athlete(
    uow: UnitOfWork,
    athlete_id: UUID,
    changes: athletes.AthleteChanges,
    *,
    aliases: Sequence[tuple[str, athletes.NameLang]] = (),
    principal: Principal,
) -> athletes.Athlete:
    """A curator corrects an athlete's details or adds names they are known by. A renamed
    athlete keeps the old names as aliases, so imports still match them. Audited."""
    actor = _require(principal, Role.CURATOR)
    before = await athletes.get_athlete(uow, athlete_id)
    updated = await athletes.update_athlete(uow, athlete_id, changes, actor)
    added = [
        name
        for name, lang in aliases
        if await athletes.add_alias(
            uow, athlete_id, name, lang=lang, kind=athletes.AliasKind.SPELLING, actor=actor
        )
    ]
    if updated == before and not added:
        return updated
    await _audit(
        uow,
        actor=actor,
        action="athlete.edited",
        entity_type="athlete",
        entity_id=athlete_id,
        before=_athlete_fields(before),
        after={**_athlete_fields(updated), "aliases_added": added},
    )
    return updated


def _athlete_fields(athlete: athletes.Athlete) -> dict[str, Any]:
    return {
        "name_ar": athlete.names.full_ar,
        "name_en": athlete.names.full_en,
        "gender": athlete.gender.value,
        "birth_date": athlete.birth_date.isoformat() if athlete.birth_date else None,
        "governorate": athlete.governorate,
    }
