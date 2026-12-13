"""Source snapshots: a page an adapter fetched is a source document pointing at its stored copy,
and a staged result remembers which one it was read from.

Expand-only: a nullable column with a foreign key, and a partial unique index that no existing row
can break (there are no snapshots before this release).

Revision ID: 0006
Revises: 0005
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(
        "uq_source_document_r2_key",
        "source_document",
        ["r2_key"],
        unique=True,
        postgresql_where=sa.text("kind = 'snapshot'"),
    )
    op.add_column("staged_result", sa.Column("source_document_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_staged_result_source_document_id_source_document"),
        "staged_result",
        "source_document",
        ["source_document_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("fk_staged_result_source_document_id_source_document"),
        "staged_result",
        type_="foreignkey",
    )
    op.drop_column("staged_result", "source_document_id")
    op.drop_index(
        "uq_source_document_r2_key",
        table_name="source_document",
        postgresql_where=sa.text("kind = 'snapshot'"),
    )
