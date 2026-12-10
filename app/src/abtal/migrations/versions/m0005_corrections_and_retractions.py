"""Corrections and retractions: a retracted result keeps its reason, a result is corrected at most
once, and the immutability trigger also freezes ``supersedes_id`` and the retraction reason.

Expand-only: a new nullable column, two checks every existing row meets (no result has been
retracted or corrected before this release), a partial unique index, and the trigger's function
replaced in place (the trigger itself is unchanged).

Revision ID: 0005
Revises: 0004
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FROZEN = (
    "event_id, athlete_id, rank, payload, schema_version, performance, "
    "source_document_id, published_by, published_at"
)


def _function(frozen: str, *, freeze_reason: bool) -> str:
    """The trigger function: what a result says never changes; its status only moves on from
    published (and, from 0005, its retraction reason is set once, with the retraction)."""
    new = ", ".join(f"NEW.{column.strip()}" for column in frozen.split(","))
    old = ", ".join(f"OLD.{column.strip()}" for column in frozen.split(","))
    reason_rule = (
        """
    IF NEW.retraction_reason IS DISTINCT FROM OLD.retraction_reason
       AND NOT (OLD.status = 'published' AND NEW.status = 'retracted') THEN
        RAISE EXCEPTION 'result %: the retraction reason is set once, when it is retracted', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;"""
        if freeze_reason
        else ""
    )
    return f"""
CREATE OR REPLACE FUNCTION result_is_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF ({new}) IS DISTINCT FROM ({old}) THEN
        RAISE EXCEPTION 'result % is published and cannot change: publish a correction', OLD.id
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;
    IF NEW.status IS DISTINCT FROM OLD.status AND OLD.status <> 'published' THEN
        RAISE EXCEPTION 'result % is already %', OLD.id, OLD.status
            USING ERRCODE = 'integrity_constraint_violation';
    END IF;{reason_rule}
    RETURN NEW;
END $$
"""


def upgrade() -> None:
    op.add_column("result", sa.Column("retraction_reason", sa.Text(), nullable=True))
    op.create_check_constraint(
        op.f("ck_result_retraction_has_reason"),
        "result",
        "(status = 'retracted') = (retraction_reason IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_result_supersedes_another"), "result", "supersedes_id <> id"
    )
    op.create_index(
        "uq_result_supersedes_id",
        "result",
        ["supersedes_id"],
        unique=True,
        postgresql_where=sa.text("supersedes_id IS NOT NULL"),
    )
    op.execute(_function(FROZEN + ", supersedes_id", freeze_reason=True))


def downgrade() -> None:
    op.execute(_function(FROZEN, freeze_reason=False))
    op.drop_index(
        "uq_result_supersedes_id",
        table_name="result",
        postgresql_where=sa.text("supersedes_id IS NOT NULL"),
    )
    op.drop_constraint(op.f("ck_result_supersedes_another"), "result", type_="check")
    op.drop_constraint(op.f("ck_result_retraction_has_reason"), "result", type_="check")
    op.drop_column("result", "retraction_reason")
