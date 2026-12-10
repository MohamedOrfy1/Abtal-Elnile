"""Rankings and records: the ``ranking_entry`` and ``national_record`` read models.

Expand-only: two new tables, rebuilt by the worker from published results. A partial unique index
keeps one current record per sport, discipline, category and condition.

Revision ID: 0004
Revises: 0003
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "national_record",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("discipline_key", sa.Text(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("condition", sa.Text(), server_default="", nullable=False),
        sa.Column("result_id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("performance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("set_on", sa.Date(), nullable=False),
        sa.Column("is_current", sa.Boolean(), nullable=False),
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
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_national_record_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(
            ["category_id"], ["category.id"], name=op.f("fk_national_record_category_id_category")
        ),
        sa.ForeignKeyConstraint(
            ["result_id"], ["result.id"], name=op.f("fk_national_record_result_id_result")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_national_record")),
    )
    op.create_index(
        "uq_national_record_current",
        "national_record",
        ["sport_key", "discipline_key", "category_id", "condition"],
        unique=True,
        postgresql_where=sa.text("is_current"),
    )
    op.create_table(
        "ranking_entry",
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("discipline_key", sa.Text(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("season", sa.Text(), nullable=False),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("best_result_id", sa.Uuid(), nullable=False),
        sa.Column("performance", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("computed_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint("rank >= 1", name=op.f("ck_ranking_entry_rank")),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_ranking_entry_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(
            ["best_result_id"], ["result.id"], name=op.f("fk_ranking_entry_best_result_id_result")
        ),
        sa.ForeignKeyConstraint(
            ["category_id"], ["category.id"], name=op.f("fk_ranking_entry_category_id_category")
        ),
        sa.PrimaryKeyConstraint(
            "sport_key",
            "discipline_key",
            "category_id",
            "season",
            "athlete_id",
            name=op.f("pk_ranking_entry"),
        ),
    )
    op.create_index(
        "ix_ranking_entry_order",
        "ranking_entry",
        ["sport_key", "discipline_key", "category_id", "season", "rank"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_ranking_entry_order", table_name="ranking_entry")
    op.drop_table("ranking_entry")
    op.drop_index(
        "uq_national_record_current",
        table_name="national_record",
        postgresql_where=sa.text("is_current"),
    )
    op.drop_table("national_record")
