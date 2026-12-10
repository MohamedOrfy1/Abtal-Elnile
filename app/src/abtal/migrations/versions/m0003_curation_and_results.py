"""Curation and results: ingestion batches, staged results, match candidates and the audit log;
published results and their source documents.

Expand-only: new tables, plus two triggers that keep promises in the database itself:

- ``result_is_immutable``: what a published result says (event, athlete, rank, payload, schema
  version, performance) never changes, and its status only moves from published to superseded or
  retracted. A correction is a new row (CLAUDE.md invariant).
- ``audit_log_append_only``: audit entries can be added, never changed or deleted (FR-16).

Revision ID: 0003
Revises: 0002
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# One statement per string: asyncpg runs each separately.
RESULT_IS_IMMUTABLE = (
    """
CREATE FUNCTION result_is_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF (NEW.event_id, NEW.athlete_id, NEW.rank, NEW.payload, NEW.schema_version, NEW.performance,
        NEW.source_document_id, NEW.published_by, NEW.published_at)
       IS DISTINCT FROM
       (OLD.event_id, OLD.athlete_id, OLD.rank, OLD.payload, OLD.schema_version, OLD.performance,
        OLD.source_document_id, OLD.published_by, OLD.published_at) THEN
        RAISE EXCEPTION 'result % is published and cannot change: publish a correction', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND OLD.status <> 'published' THEN
        RAISE EXCEPTION 'result % is already %', OLD.id, OLD.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    RETURN NEW;
END $$
""",
    """
CREATE TRIGGER result_is_immutable BEFORE UPDATE ON result
    FOR EACH ROW EXECUTE FUNCTION result_is_immutable()
""",
)

AUDIT_LOG_APPEND_ONLY = (
    """
CREATE FUNCTION audit_log_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the audit log is append-only'
        USING ERRCODE = 'integrity_constraint_violation';
END $$
""",
    """
CREATE TRIGGER audit_log_append_only BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_append_only()
""",
)


def upgrade() -> None:
    op.create_table(
        "audit_log",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("actor", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("entity_type", sa.Text(), nullable=False),
        sa.Column("entity_id", sa.Text(), nullable=False),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_log")),
    )
    op.create_index("ix_audit_log_entity", "audit_log", ["entity_type", "entity_id"], unique=False)
    op.create_table(
        "source_document",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("r2_key", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind <> 'url' OR url IS NOT NULL", name=op.f("ck_source_document_url_has_url")
        ),
        sa.CheckConstraint(
            "kind = 'url' OR r2_key IS NOT NULL", name=op.f("ck_source_document_file_has_r2_key")
        ),
        sa.CheckConstraint(
            "kind IN ('url', 'upload', 'snapshot')", name=op.f("ck_source_document_kind")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_source_document")),
    )
    op.create_index(
        "uq_source_document_url",
        "source_document",
        ["url"],
        unique=True,
        postgresql_where=sa.text("kind = 'url'"),
    )
    op.create_table(
        "ingestion_batch",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=True),
        sa.Column("content_hash", sa.Text(), nullable=True),
        sa.Column("started_by", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("row_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("staged_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("invalid_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("duplicate_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column(
            "skipped", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('adapter', 'csv', 'manual')", name=op.f("ck_ingestion_batch_kind")
        ),
        sa.CheckConstraint(
            "status IN ('received', 'staged', 'failed')", name=op.f("ck_ingestion_batch_status")
        ),
        sa.ForeignKeyConstraint(
            ["sport_key"], ["sport.key"], name=op.f("fk_ingestion_batch_sport_key_sport")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_ingestion_batch")),
    )
    op.create_table(
        "result",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("performance", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("source_document_id", sa.Uuid(), nullable=False),
        sa.Column("published_by", sa.Text(), nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('published', 'superseded', 'retracted')", name=op.f("ck_result_status")
        ),
        sa.CheckConstraint("rank IS NULL OR rank >= 1", name=op.f("ck_result_rank_is_a_placing")),
        sa.CheckConstraint("schema_version >= 1", name=op.f("ck_result_schema_version")),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_result_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(["event_id"], ["event.id"], name=op.f("fk_result_event_id_event")),
        sa.ForeignKeyConstraint(
            ["source_document_id"],
            ["source_document.id"],
            name=op.f("fk_result_source_document_id_source_document"),
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"], ["result.id"], name=op.f("fk_result_supersedes_id_result")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_result")),
    )
    op.create_index(op.f("ix_result_athlete_id"), "result", ["athlete_id"], unique=False)
    op.create_index(op.f("ix_result_event_id"), "result", ["event_id"], unique=False)
    op.create_table(
        "staged_result",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("external_key", sa.Text(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=True),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
        sa.Column("competition_name_en", sa.Text(), nullable=True),
        sa.Column("competition_name_ar", sa.Text(), nullable=True),
        sa.Column("competition_level", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=True),
        sa.Column("discipline_key", sa.Text(), nullable=True),
        sa.Column("category_key", sa.Text(), nullable=True),
        sa.Column("round", sa.Text(), nullable=False),
        sa.Column("athlete_name_en", sa.Text(), nullable=True),
        sa.Column("athlete_name_ar", sa.Text(), nullable=True),
        sa.Column("athlete_birth_date", sa.Date(), nullable=True),
        sa.Column("athlete_club", sa.Text(), nullable=True),
        sa.Column("athlete_external_id", sa.Text(), nullable=True),
        sa.Column("rank", sa.Integer(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "validation_errors",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="[]",
            nullable=False,
        ),
        sa.Column("match_status", sa.Text(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=True),
        sa.Column("review_status", sa.Text(), nullable=False),
        sa.Column("entered_by", sa.Text(), nullable=False),
        sa.Column("verified_by", sa.Text(), nullable=True),
        sa.Column("rejection_reason", sa.Text(), nullable=True),
        sa.Column("result_id", sa.Uuid(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(match_status IN ('confirmed', 'new')) = (athlete_id IS NOT NULL)",
            name=op.f("ck_staged_result_athlete_once_matched"),
        ),
        sa.CheckConstraint(
            "(review_status = 'published') = (result_id IS NOT NULL)",
            name=op.f("ck_staged_result_published_has_result"),
        ),
        sa.CheckConstraint(
            "match_status IN ('unmatched', 'suggested', 'confirmed', 'new')",
            name=op.f("ck_staged_result_match_status"),
        ),
        sa.CheckConstraint(
            "review_status <> 'rejected' OR rejection_reason IS NOT NULL",
            name=op.f("ck_staged_result_rejected_has_reason"),
        ),
        sa.CheckConstraint(
            "review_status IN ('pending', 'verified', 'rejected', 'published')",
            name=op.f("ck_staged_result_review_status"),
        ),
        sa.CheckConstraint(
            "review_status NOT IN ('verified', 'published') OR verified_by IS NOT NULL",
            name=op.f("ck_staged_result_verified_has_verifier"),
        ),
        sa.CheckConstraint(
            "verified_by IS NULL OR verified_by <> entered_by",
            name=op.f("ck_staged_result_four_eyes"),
        ),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_staged_result_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["ingestion_batch.id"],
            name=op.f("fk_staged_result_batch_id_ingestion_batch"),
        ),
        sa.ForeignKeyConstraint(
            ["result_id"], ["result.id"], name=op.f("fk_staged_result_result_id_result")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_staged_result")),
        sa.UniqueConstraint("external_key", name=op.f("uq_staged_result_external_key")),
    )
    op.create_index(op.f("ix_staged_result_batch_id"), "staged_result", ["batch_id"], unique=False)
    op.create_index(
        op.f("ix_staged_result_review_status"), "staged_result", ["review_status"], unique=False
    )
    op.create_table(
        "match_candidate",
        sa.Column("staged_result_id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Float(), nullable=False),
        sa.Column(
            "reasons", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("score >= 0 AND score <= 1", name=op.f("ck_match_candidate_score")),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_match_candidate_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(
            ["staged_result_id"],
            ["staged_result.id"],
            name=op.f("fk_match_candidate_staged_result_id_staged_result"),
        ),
        sa.PrimaryKeyConstraint("staged_result_id", "athlete_id", name=op.f("pk_match_candidate")),
    )
    for statement in (*RESULT_IS_IMMUTABLE, *AUDIT_LOG_APPEND_ONLY):
        op.execute(statement)


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_log_append_only ON audit_log")
    op.execute("DROP FUNCTION audit_log_append_only()")
    op.execute("DROP TRIGGER result_is_immutable ON result")
    op.execute("DROP FUNCTION result_is_immutable()")
    op.drop_table("match_candidate")
    op.drop_index(op.f("ix_staged_result_review_status"), table_name="staged_result")
    op.drop_index(op.f("ix_staged_result_batch_id"), table_name="staged_result")
    op.drop_table("staged_result")
    op.drop_index(op.f("ix_result_event_id"), table_name="result")
    op.drop_index(op.f("ix_result_athlete_id"), table_name="result")
    op.drop_table("result")
    op.drop_table("ingestion_batch")
    op.drop_index(
        "uq_source_document_url",
        table_name="source_document",
        postgresql_where=sa.text("kind = 'url'"),
    )
    op.drop_table("source_document")
    op.drop_index("ix_audit_log_entity", table_name="audit_log")
    op.drop_table("audit_log")
