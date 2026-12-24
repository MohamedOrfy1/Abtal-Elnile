"""Curation storage: ingestion batches, staged results, match candidates and the audit log.

Staged results live apart from results until an editor publishes them, so nothing unreviewed can
leak into public queries (domain model). The database holds the rules a service bug must never
break: one staged row per external key, nobody verifying their own entry, and an audit log that
can only grow (migration 0003 adds the trigger that refuses UPDATE and DELETE on it).
"""

from collections.abc import Iterable, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    RowMapping,
    Table,
    Text,
    Uuid,
    cast,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, insert
from sqlalchemy.ext.asyncio import AsyncSession

from abtal.modules.curation.domain import (
    AthleteFields,
    AuditEntry,
    AuditFilter,
    Batch,
    BatchKind,
    BatchStatus,
    Candidate,
    EventRound,
    MatchStatus,
    ReviewStatus,
    SkippedRow,
    SourceGroup,
    StagedFilter,
    StagedResult,
)
from abtal.platform.db import metadata, timestamps
from abtal.sports.contracts import CompetitionLevel, ValidationIssue

ingestion_batch = Table(
    "ingestion_batch",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("kind", Text, nullable=False),
    Column("source_key", Text, nullable=False),
    Column("sport_key", Text, ForeignKey("sport.key"), nullable=False),
    Column("filename", Text),
    Column("content", LargeBinary),  # the uploaded CSV, kept as evidence of what was imported
    Column("content_hash", Text),  # SHA-256 of the content
    Column("started_by", Text, nullable=False),
    Column("status", Text, nullable=False),
    Column("row_count", Integer, nullable=False, server_default="0"),
    Column("staged_count", Integer, nullable=False, server_default="0"),
    Column("invalid_count", Integer, nullable=False, server_default="0"),
    Column("duplicate_count", Integer, nullable=False, server_default="0"),
    Column("skipped", JSONB, nullable=False, server_default="[]"),
    Column("error", Text),
    Column("completed_at", DateTime(timezone=True)),
    *timestamps(),
    CheckConstraint("kind IN ('adapter', 'csv', 'manual')", name="kind"),
    CheckConstraint("status IN ('received', 'staged', 'failed')", name="status"),
)

staged_result = Table(
    "staged_result",
    metadata,
    Column("id", Uuid, primary_key=True),
    Column("batch_id", Uuid, ForeignKey("ingestion_batch.id"), nullable=False, index=True),
    Column("external_key", Text, nullable=False, unique=True),  # re-imports can't duplicate
    Column("row_number", Integer),
    Column("sport_key", Text, nullable=False),
    Column("source_url", Text),
    Column("competition_name_en", Text),
    Column("competition_name_ar", Text),
    Column("competition_level", Text, nullable=False),
    Column("event_date", Date),
    Column("discipline_key", Text),
    Column("category_key", Text),
    Column("round", Text, nullable=False),
    # The athlete as the source wrote them.
    Column("athlete_name_en", Text),
    Column("athlete_name_ar", Text),
    Column("athlete_birth_date", Date),
    Column("athlete_club", Text),
    Column("athlete_external_id", Text),
    Column("rank", Integer),
    Column("payload", JSONB, nullable=False),
    Column("schema_version", Integer, nullable=False),
    Column("validation_errors", JSONB, nullable=False, server_default="[]"),
    Column("match_status", Text, nullable=False),
    Column("athlete_id", Uuid, ForeignKey("athlete.id")),
    Column("review_status", Text, nullable=False, index=True),
    Column("entered_by", Text, nullable=False),
    Column("verified_by", Text),
    # Who changed the row before review (PATCH): none of them may verify it either.
    Column("edited_by", ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")),
    Column("rejection_reason", Text),
    Column("result_id", Uuid, ForeignKey("result.id")),
    # The stored page an adapter read the row from (competitions' source_document).
    Column("source_document_id", Uuid, ForeignKey("source_document.id")),
    *timestamps(),
    CheckConstraint(
        "match_status IN ('unmatched', 'suggested', 'confirmed', 'new')", name="match_status"
    ),
    CheckConstraint(
        "review_status IN ('pending', 'verified', 'rejected', 'published')", name="review_status"
    ),
    CheckConstraint(
        "(match_status IN ('confirmed', 'new')) = (athlete_id IS NOT NULL)",
        name="athlete_once_matched",
    ),
    # Whoever entered a staged result cannot verify it (CLAUDE.md invariant).
    CheckConstraint("verified_by IS NULL OR verified_by <> entered_by", name="four_eyes"),
    CheckConstraint(
        "verified_by IS NULL OR NOT (verified_by = ANY (edited_by))", name="four_eyes_after_edits"
    ),
    CheckConstraint(
        "review_status NOT IN ('verified', 'published') OR verified_by IS NOT NULL",
        name="verified_has_verifier",
    ),
    CheckConstraint(
        "(review_status = 'published') = (result_id IS NOT NULL)", name="published_has_result"
    ),
    CheckConstraint(
        "review_status <> 'rejected' OR rejection_reason IS NOT NULL", name="rejected_has_reason"
    ),
)

match_candidate = Table(
    "match_candidate",
    metadata,
    Column("staged_result_id", Uuid, ForeignKey("staged_result.id"), primary_key=True),
    Column("athlete_id", Uuid, ForeignKey("athlete.id"), primary_key=True),
    Column("score", Float, nullable=False),
    Column("reasons", JSONB, nullable=False, server_default="[]"),
    *timestamps(),
    CheckConstraint("score >= 0 AND score <= 1", name="score"),
)

audit_log = Table(
    "audit_log",
    metadata,
    Column("id", BigInteger, Identity(always=True), primary_key=True),
    Column("actor", JSONB, nullable=False),  # {type, id, role}
    Column("action", Text, nullable=False),  # "staged_result.verified"
    Column("entity_type", Text, nullable=False),
    Column("entity_id", Text, nullable=False),
    Column("before", JSONB),
    Column("after", JSONB),
    Column("at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Index("ix_audit_log_entity", "entity_type", "entity_id"),
)


# ---------------------------------------------------------------- batches


def _issues_json(issues: Iterable[ValidationIssue]) -> list[dict[str, str]]:
    return [{"pointer": i.pointer, "message": i.message} for i in issues]


def _issues(stored: Sequence[dict[str, str]]) -> tuple[ValidationIssue, ...]:
    return tuple(ValidationIssue(i["pointer"], i["message"]) for i in stored)


def _batch(row: RowMapping) -> Batch:
    return Batch(
        id=row["id"],
        kind=BatchKind(row["kind"]),
        source_key=row["source_key"],
        sport_key=row["sport_key"],
        filename=row["filename"],
        started_by=row["started_by"],
        status=BatchStatus(row["status"]),
        row_count=row["row_count"],
        staged_count=row["staged_count"],
        invalid_count=row["invalid_count"],
        duplicate_count=row["duplicate_count"],
        skipped=tuple(SkippedRow(s["row_number"], _issues(s["issues"])) for s in row["skipped"]),
        error=row["error"],
        created_at=row["created_at"],
        completed_at=row["completed_at"],
    )


async def insert_batch(
    session: AsyncSession, item: Batch, *, content: bytes | None, content_hash: str | None
) -> None:
    await session.execute(
        ingestion_batch.insert().values(
            id=item.id,
            kind=item.kind.value,
            source_key=item.source_key,
            sport_key=item.sport_key,
            filename=item.filename,
            content=content,
            content_hash=content_hash,
            started_by=item.started_by,
            status=item.status.value,
        )
    )


async def get_batch(
    session: AsyncSession, batch_id: UUID, *, for_update: bool = False
) -> Batch | None:
    query = select(ingestion_batch).where(ingestion_batch.c.id == batch_id)
    rows = await session.execute(query.with_for_update() if for_update else query)
    row = rows.mappings().first()
    return _batch(row) if row else None


async def batch_content(session: AsyncSession, batch_id: UUID) -> bytes | None:
    content: bytes | None = await session.scalar(
        select(ingestion_batch.c.content).where(ingestion_batch.c.id == batch_id)
    )
    return content


async def finish_batch(session: AsyncSession, item: Batch) -> None:
    await session.execute(
        update(ingestion_batch)
        .where(ingestion_batch.c.id == item.id)
        .values(
            status=item.status.value,
            row_count=item.row_count,
            staged_count=item.staged_count,
            invalid_count=item.invalid_count,
            duplicate_count=item.duplicate_count,
            skipped=[
                {"row_number": s.row_number, "issues": _issues_json(s.issues)} for s in item.skipped
            ],
            error=item.error,
            completed_at=func.now(),
            updated_at=func.now(),
        )
    )


# ---------------------------------------------------------------- staged results


def _staged_values(item: StagedResult) -> dict[str, Any]:
    return {
        "id": item.id,
        "batch_id": item.batch_id,
        "external_key": item.external_key,
        "row_number": item.row_number,
        "sport_key": item.sport_key,
        "source_url": item.source_url,
        "competition_name_en": item.competition_name_en,
        "competition_name_ar": item.competition_name_ar,
        "competition_level": item.competition_level.value,
        "event_date": item.event_date,
        "discipline_key": item.discipline_key,
        "category_key": item.category_key,
        "round": item.round.value,
        "athlete_name_en": item.athlete.name_en,
        "athlete_name_ar": item.athlete.name_ar,
        "athlete_birth_date": item.athlete.birth_date,
        "athlete_club": item.athlete.club,
        "athlete_external_id": item.athlete.external_id,
        "rank": item.rank,
        "payload": item.payload,
        "schema_version": item.schema_version,
        "validation_errors": _issues_json(item.validation_errors),
        "match_status": item.match_status.value,
        "athlete_id": item.athlete_id,
        "review_status": item.review_status.value,
        "entered_by": item.entered_by,
        "verified_by": item.verified_by,
        "edited_by": list(item.edited_by),
        "rejection_reason": item.rejection_reason,
        "result_id": item.result_id,
        "source_document_id": item.source_document_id,
    }


def _staged(row: RowMapping, candidates: tuple[Candidate, ...] = ()) -> StagedResult:
    return StagedResult(
        id=row["id"],
        batch_id=row["batch_id"],
        external_key=row["external_key"],
        row_number=row["row_number"],
        sport_key=row["sport_key"],
        source_url=row["source_url"],
        competition_name_en=row["competition_name_en"],
        competition_name_ar=row["competition_name_ar"],
        competition_level=CompetitionLevel(row["competition_level"]),
        event_date=row["event_date"],
        discipline_key=row["discipline_key"],
        category_key=row["category_key"],
        round=EventRound(row["round"]),
        athlete=AthleteFields(
            name_en=row["athlete_name_en"],
            name_ar=row["athlete_name_ar"],
            birth_date=row["athlete_birth_date"],
            club=row["athlete_club"],
            external_id=row["athlete_external_id"],
        ),
        rank=row["rank"],
        payload=row["payload"],
        schema_version=row["schema_version"],
        validation_errors=_issues(row["validation_errors"]),
        match_status=MatchStatus(row["match_status"]),
        athlete_id=row["athlete_id"],
        review_status=ReviewStatus(row["review_status"]),
        entered_by=row["entered_by"],
        verified_by=row["verified_by"],
        edited_by=tuple(row["edited_by"] or ()),
        rejection_reason=row["rejection_reason"],
        result_id=row["result_id"],
        candidates=candidates,
        source_document_id=row["source_document_id"],
    )


async def stage(session: AsyncSession, item: StagedResult) -> bool:
    """Stage the row; False if its external key was already staged (a re-upload)."""
    added = await session.execute(
        insert(staged_result)
        .values(_staged_values(item))
        .on_conflict_do_nothing(index_elements=[staged_result.c.external_key])
        .returning(staged_result.c.id)
    )
    if added.first() is None:
        return False
    if item.candidates:
        await session.execute(
            match_candidate.insert(),
            [
                {
                    "staged_result_id": item.id,
                    "athlete_id": c.athlete_id,
                    "score": c.score,
                    "reasons": list(c.reasons),
                }
                for c in item.candidates
            ],
        )
    return True


async def get_staged(
    session: AsyncSession, staged_id: UUID, *, for_update: bool = False
) -> StagedResult | None:
    query = select(staged_result).where(staged_result.c.id == staged_id)
    row = (await session.execute(query.with_for_update() if for_update else query)).mappings()
    found = row.first()
    if found is None:
        return None
    return _staged(found, (await candidates_of(session, [staged_id])).get(staged_id, ()))


async def list_staged(
    session: AsyncSession, filters: StagedFilter, *, limit: int, after: UUID | None
) -> list[StagedResult]:
    """Oldest first (UUIDv7 order), ``limit`` rows after the ``after`` cursor."""
    query = select(staged_result).where(*_filtered(filters)).order_by(staged_result.c.id)
    if after is not None:
        query = query.where(staged_result.c.id > after)
    rows = (await session.execute(query.limit(limit))).mappings().all()
    candidates = await candidates_of(session, [row["id"] for row in rows])
    return [_staged(row, candidates.get(row["id"], ())) for row in rows]


def _filtered(filters: StagedFilter) -> list[Any]:
    found: list[Any] = []
    if filters.batch_id is not None:
        found.append(staged_result.c.batch_id == filters.batch_id)
    if filters.review_status is not None:
        found.append(staged_result.c.review_status == filters.review_status.value)
    if filters.match_status is not None:
        found.append(staged_result.c.match_status == filters.match_status.value)
    if filters.sport_key is not None:
        found.append(staged_result.c.sport_key == filters.sport_key)
    if filters.athlete_external_id is not None:
        found.append(staged_result.c.athlete_external_id == filters.athlete_external_id)
    return found


async def unmatched_with_source(session: AsyncSession, filters: StagedFilter) -> list[StagedResult]:
    """Pending rows that carry a source ID and have no athlete yet, oldest first: what "create
    athletes from source IDs" works through."""
    query = (
        select(staged_result)
        .where(
            *_filtered(filters),
            staged_result.c.athlete_external_id.is_not(None),
            staged_result.c.review_status == ReviewStatus.PENDING.value,
            staged_result.c.match_status.in_(
                [MatchStatus.UNMATCHED.value, MatchStatus.SUGGESTED.value]
            ),
        )
        .order_by(staged_result.c.id)
    )
    return [_staged(row) for row in (await session.execute(query)).mappings()]


async def unmatched_without_source(
    session: AsyncSession, filters: StagedFilter
) -> list[StagedResult]:
    """Pending rows with neither a source ID nor an athlete, oldest first: what "create athletes
    from names" groups by name."""
    query = (
        select(staged_result)
        .where(
            *_filtered(filters),
            staged_result.c.athlete_external_id.is_(None),
            staged_result.c.athlete_id.is_(None),
            staged_result.c.review_status == ReviewStatus.PENDING.value,
            staged_result.c.match_status.in_(
                [MatchStatus.UNMATCHED.value, MatchStatus.SUGGESTED.value]
            ),
        )
        .order_by(staged_result.c.id)
    )
    return [_staged(row) for row in (await session.execute(query)).mappings()]


async def approval_candidates(session: AsyncSession, filters: StagedFilter) -> list[StagedResult]:
    """Pending and verified rows under the filters, oldest first: what "approve all" considers."""
    query = (
        select(staged_result)
        .where(
            *_filtered(filters),
            staged_result.c.review_status.in_(
                [ReviewStatus.PENDING.value, ReviewStatus.VERIFIED.value]
            ),
        )
        .order_by(staged_result.c.id)
    )
    return [_staged(row) for row in (await session.execute(query)).mappings()]


async def source_groups(session: AsyncSession, filters: StagedFilter) -> list[SourceGroup]:
    """Pending rows grouped by source athlete, the largest group first."""
    key = func.coalesce(staged_result.c.athlete_external_id, staged_result.c.athlete_name_en)
    unmatched = staged_result.c.match_status.in_(
        [MatchStatus.UNMATCHED.value, MatchStatus.SUGGESTED.value]
    )
    query = (
        select(
            key.label("key"),
            staged_result.c.athlete_external_id.label("external_id"),
            func.min(staged_result.c.athlete_name_en).label("name_en"),
            func.min(staged_result.c.athlete_name_ar).label("name_ar"),
            func.count().label("rows"),
            func.count().filter(unmatched).label("unmatched"),
            func.min(cast(staged_result.c.athlete_id, Text)).label("athlete_id"),
        )
        .where(*_filtered(filters), staged_result.c.review_status == ReviewStatus.PENDING.value)
        .group_by(key, staged_result.c.athlete_external_id)
        .order_by(func.count().desc(), key)
    )
    return [
        SourceGroup(
            key=row["key"] or "",
            external_id=row["external_id"],
            name_en=row["name_en"],
            name_ar=row["name_ar"],
            rows=row["rows"],
            unmatched=row["unmatched"],
            athlete_id=UUID(row["athlete_id"]) if row["athlete_id"] else None,
        )
        for row in (await session.execute(query)).mappings()
    ]


async def repoint_staged(session: AsyncSession, from_id: UUID, into_id: UUID) -> list[UUID]:
    """Staged results still under review that name the merged athlete now name the survivor."""
    rows = await session.execute(
        update(staged_result)
        .where(
            staged_result.c.athlete_id == from_id,
            staged_result.c.review_status.in_(
                [ReviewStatus.PENDING.value, ReviewStatus.VERIFIED.value]
            ),
        )
        .values(athlete_id=into_id, updated_at=func.now())
        .returning(staged_result.c.id)
    )
    return list(rows.scalars())


async def unmatched_with_external_id(
    session: AsyncSession, external_id: str, *, except_id: UUID
) -> list[StagedResult]:
    """Pending staged results of the same source athlete still waiting for a match, locked in ID
    order (so two curators matching at once can't deadlock)."""
    query = (
        select(staged_result)
        .where(
            staged_result.c.athlete_external_id == external_id,
            staged_result.c.id != except_id,
            staged_result.c.review_status == ReviewStatus.PENDING.value,
            staged_result.c.match_status.in_(
                [MatchStatus.UNMATCHED.value, MatchStatus.SUGGESTED.value]
            ),
        )
        .order_by(staged_result.c.id)
        .with_for_update()
    )
    rows = (await session.execute(query)).mappings().all()
    return [_staged(row) for row in rows]


async def candidates_of(
    session: AsyncSession, staged_ids: Sequence[UUID]
) -> dict[UUID, tuple[Candidate, ...]]:
    if not staged_ids:
        return {}
    rows = await session.execute(
        select(match_candidate)
        .where(match_candidate.c.staged_result_id.in_(staged_ids))
        .order_by(match_candidate.c.score.desc(), match_candidate.c.athlete_id)
    )
    found: dict[UUID, list[Candidate]] = {}
    for row in rows.mappings():
        found.setdefault(row["staged_result_id"], []).append(
            Candidate(row["athlete_id"], row["score"], tuple(row["reasons"]))
        )
    return {key: tuple(value) for key, value in found.items()}


async def save_review(session: AsyncSession, item: StagedResult) -> None:
    """Store the review fields: match, review status, verifier, rejection, result."""
    await session.execute(
        update(staged_result)
        .where(staged_result.c.id == item.id)
        .values(
            match_status=item.match_status.value,
            athlete_id=item.athlete_id,
            review_status=item.review_status.value,
            verified_by=item.verified_by,
            rejection_reason=item.rejection_reason,
            result_id=item.result_id,
            updated_at=func.now(),
        )
    )


async def save_details(session: AsyncSession, item: StagedResult) -> None:
    """Store an edit: the event and result fields, the problems found again, and who edited."""
    await session.execute(
        update(staged_result)
        .where(staged_result.c.id == item.id)
        .values(
            source_url=item.source_url,
            competition_name_en=item.competition_name_en,
            competition_name_ar=item.competition_name_ar,
            competition_level=item.competition_level.value,
            event_date=item.event_date,
            discipline_key=item.discipline_key,
            category_key=item.category_key,
            round=item.round.value,
            rank=item.rank,
            payload=item.payload,
            validation_errors=_issues_json(item.validation_errors),
            edited_by=list(item.edited_by),
            updated_at=func.now(),
        )
    )


# ---------------------------------------------------------------- audit log


async def append_audit(
    session: AsyncSession,
    *,
    actor: dict[str, Any],
    action: str,
    entity_type: str,
    entity_id: UUID | str,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> None:
    await session.execute(
        audit_log.insert().values(
            actor=actor,
            action=action,
            entity_type=entity_type,
            entity_id=str(entity_id),
            before=before,
            after=after,
        )
    )


async def audit_entries(
    session: AsyncSession, entity_type: str, entity_id: UUID | str
) -> list[RowMapping]:
    rows = await session.execute(
        select(audit_log)
        .where(audit_log.c.entity_type == entity_type, audit_log.c.entity_id == str(entity_id))
        .order_by(audit_log.c.id)
    )
    return list(rows.mappings())


async def list_audit(
    session: AsyncSession, filters: AuditFilter, *, limit: int, before: int | None
) -> list[AuditEntry]:
    """Newest first, ``limit`` entries older than the ``before`` cursor (an entry's id)."""
    query = select(audit_log).order_by(audit_log.c.id.desc()).limit(limit)
    if before is not None:
        query = query.where(audit_log.c.id < before)
    if filters.entity_type is not None:
        query = query.where(audit_log.c.entity_type == filters.entity_type)
    if filters.entity_id is not None:
        query = query.where(audit_log.c.entity_id == filters.entity_id)
    if filters.actor is not None:
        query = query.where(audit_log.c.actor["id"].astext == filters.actor)
    if filters.since is not None:
        query = query.where(audit_log.c.at >= filters.since)
    if filters.until is not None:
        query = query.where(audit_log.c.at < filters.until)
    return [
        AuditEntry(
            id=row["id"],
            at=row["at"],
            actor=row["actor"],
            action=row["action"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            before=row["before"],
            after=row["after"],
        )
        for row in (await session.execute(query)).mappings()
    ]
