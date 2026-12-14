"""Editing a staged result: who changed it before review, so none of them can verify it.

Expand-only: a column with a default every existing row meets (nobody edited them), and a CHECK
those rows already satisfy.

Revision ID: 0007
Revises: 0006
Created: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "staged_result",
        sa.Column(
            "edited_by",
            postgresql.ARRAY(sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::text[]"),
        ),
    )
    op.create_check_constraint(
        op.f("ck_staged_result_four_eyes_after_edits"),
        "staged_result",
        "verified_by IS NULL OR NOT (verified_by = ANY (edited_by))",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_staged_result_four_eyes_after_edits"), "staged_result", type_="check"
    )
    op.drop_column("staged_result", "edited_by")
