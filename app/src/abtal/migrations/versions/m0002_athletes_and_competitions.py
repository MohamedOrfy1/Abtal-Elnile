"""Athletes and competitions: athletes, aliases, external IDs, organizations, affiliations; the
sport catalog (sport, discipline, category), competitions and events.

Expand-only: new tables and two Postgres extensions, nothing existing changes.

Revision ID: 0002
Revises: 0001
Created: 2026-12-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # pg_trgm: fuzzy name matching on aliases. btree_gist: plain columns in the affiliation
    # exclusion constraint. Both are trusted extensions, so the database owner can create them.
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS btree_gist")
    op.create_table(
        "athlete",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("slug", sa.Text(), nullable=False),
        sa.Column("given_name_ar", sa.Text(), nullable=True),
        sa.Column("family_name_ar", sa.Text(), nullable=True),
        sa.Column("given_name_en", sa.Text(), nullable=True),
        sa.Column("family_name_en", sa.Text(), nullable=True),
        sa.Column("gender", sa.Text(), nullable=False),
        sa.Column("birth_date", sa.Date(), nullable=True),
        sa.Column("governorate", sa.Text(), nullable=True),
        sa.Column("photo_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("merged_into_id", sa.Uuid(), nullable=True),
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
            "(status = 'merged') = (merged_into_id IS NOT NULL)",
            name=op.f("ck_athlete_merged_has_survivor"),
        ),
        sa.CheckConstraint("gender IN ('m', 'f')", name=op.f("ck_athlete_gender")),
        sa.CheckConstraint("status IN ('active', 'merged')", name=op.f("ck_athlete_status")),
        sa.CheckConstraint(
            "(given_name_ar IS NOT NULL AND family_name_ar IS NOT NULL)"
            " OR (given_name_en IS NOT NULL AND family_name_en IS NOT NULL)",
            name=op.f("ck_athlete_has_a_full_name"),
        ),
        sa.ForeignKeyConstraint(
            ["merged_into_id"], ["athlete.id"], name=op.f("fk_athlete_merged_into_id_athlete")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_athlete")),
        sa.UniqueConstraint("slug", name=op.f("uq_athlete_slug")),
    )
    op.create_table(
        "organization",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("country", sa.Text(), nullable=False),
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
        sa.CheckConstraint("country ~ '^[A-Z]{3}$'", name=op.f("ck_organization_country_code")),
        sa.CheckConstraint(
            "type IN ('club', 'national_team', 'federation')", name=op.f("ck_organization_type")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_organization")),
        sa.UniqueConstraint("id", "type", name=op.f("uq_organization_id_type")),
    )
    op.create_table(
        "sport",
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("plugin_version", sa.Text(), nullable=False),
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
        sa.PrimaryKeyConstraint("key", name=op.f("pk_sport")),
    )
    op.create_table(
        "affiliation",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("organization_id", sa.Uuid(), nullable=False),
        sa.Column("organization_type", sa.Text(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("valid_from", sa.Date(), nullable=False),
        sa.Column("valid_to", sa.Date(), nullable=True),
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
        postgresql.ExcludeConstraint(
            (sa.column("athlete_id"), "="),
            (sa.column("sport_key"), "="),
            (sa.column("organization_type"), "="),
            (sa.text("daterange(valid_from, valid_to, '[)')"), "&&"),
            using="gist",
            name="ex_affiliation_no_overlap",
        ),
        sa.CheckConstraint(
            "valid_to IS NULL OR valid_to > valid_from", name=op.f("ck_affiliation_period")
        ),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_affiliation_athlete_id_athlete")
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "organization_type"],
            ["organization.id", "organization.type"],
            name="fk_affiliation_organization",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_affiliation")),
    )
    op.create_index(op.f("ix_affiliation_athlete_id"), "affiliation", ["athlete_id"], unique=False)
    op.create_table(
        "athlete_alias",
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
        sa.Column("normalized", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("lang", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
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
            "kind IN ('spelling', 'transliteration', 'source')", name=op.f("ck_athlete_alias_kind")
        ),
        sa.CheckConstraint("lang IN ('ar', 'en')", name=op.f("ck_athlete_alias_lang")),
        sa.ForeignKeyConstraint(
            ["athlete_id"], ["athlete.id"], name=op.f("fk_athlete_alias_athlete_id_athlete")
        ),
        sa.PrimaryKeyConstraint("athlete_id", "normalized", name=op.f("pk_athlete_alias")),
    )
    op.create_index(
        "ix_athlete_alias_normalized_trgm",
        "athlete_alias",
        ["normalized"],
        unique=False,
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.create_table(
        "athlete_external_id",
        sa.Column("source_key", sa.Text(), nullable=False),
        sa.Column("external_id", sa.Text(), nullable=False),
        sa.Column("athlete_id", sa.Uuid(), nullable=False),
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
            ["athlete_id"], ["athlete.id"], name=op.f("fk_athlete_external_id_athlete_id_athlete")
        ),
        sa.PrimaryKeyConstraint("source_key", "external_id", name=op.f("pk_athlete_external_id")),
    )
    op.create_index(
        op.f("ix_athlete_external_id_athlete_id"),
        "athlete_external_id",
        ["athlete_id"],
        unique=False,
    )
    op.create_table(
        "category",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("gender", sa.Text(), nullable=False),
        sa.Column("age_group", sa.Text(), nullable=False),
        sa.Column("weight_class", sa.Text(), nullable=True),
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
        sa.CheckConstraint("gender IN ('m', 'f', 'mixed')", name=op.f("ck_category_gender")),
        sa.ForeignKeyConstraint(
            ["sport_key"], ["sport.key"], name=op.f("fk_category_sport_key_sport")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_category")),
        sa.UniqueConstraint("id", "sport_key", name=op.f("uq_category_id_sport_key")),
        sa.UniqueConstraint("sport_key", "key", name=op.f("uq_category_sport_key_key")),
    )
    op.create_table(
        "competition",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=True),
        sa.Column("name_en", sa.Text(), nullable=False),
        sa.Column("level", sa.Text(), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("country", sa.Text(), nullable=False),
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
        sa.CheckConstraint("country ~ '^[A-Z]{3}$'", name=op.f("ck_competition_country_code")),
        sa.CheckConstraint(
            "level IN ('local', 'national', 'continental', 'world')",
            name=op.f("ck_competition_level"),
        ),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_competition_dates")),
        sa.ForeignKeyConstraint(
            ["sport_key"], ["sport.key"], name=op.f("fk_competition_sport_key_sport")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_competition")),
        sa.UniqueConstraint("id", "sport_key", name=op.f("uq_competition_id_sport_key")),
    )
    op.create_index(op.f("ix_competition_sport_key"), "competition", ["sport_key"], unique=False)
    op.create_table(
        "discipline",
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("name_ar", sa.Text(), nullable=False),
        sa.Column("name_en", sa.Text(), nullable=False),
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
            ["sport_key"], ["sport.key"], name=op.f("fk_discipline_sport_key_sport")
        ),
        sa.PrimaryKeyConstraint("sport_key", "key", name=op.f("pk_discipline")),
    )
    op.create_table(
        "event",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("competition_id", sa.Uuid(), nullable=False),
        sa.Column("sport_key", sa.Text(), nullable=False),
        sa.Column("discipline_key", sa.Text(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("round", sa.Text(), nullable=False),
        sa.Column("event_date", sa.Date(), nullable=False),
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
            "round IN ('heat', 'semi', 'final', 'draw')", name=op.f("ck_event_round")
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "sport_key"],
            ["category.id", "category.sport_key"],
            name="fk_event_category",
        ),
        sa.ForeignKeyConstraint(
            ["competition_id", "sport_key"],
            ["competition.id", "competition.sport_key"],
            name="fk_event_competition",
        ),
        sa.ForeignKeyConstraint(
            ["sport_key", "discipline_key"],
            ["discipline.sport_key", "discipline.key"],
            name="fk_event_discipline",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_event")),
    )
    op.create_index(op.f("ix_event_competition_id"), "event", ["competition_id"], unique=False)


def downgrade() -> None:
    # The extensions stay: dropping them could break anything else that came to rely on them.
    op.drop_index(op.f("ix_event_competition_id"), table_name="event")
    op.drop_table("event")
    op.drop_table("discipline")
    op.drop_index(op.f("ix_competition_sport_key"), table_name="competition")
    op.drop_table("competition")
    op.drop_table("category")
    op.drop_index(op.f("ix_athlete_external_id_athlete_id"), table_name="athlete_external_id")
    op.drop_table("athlete_external_id")
    op.drop_index(
        "ix_athlete_alias_normalized_trgm",
        table_name="athlete_alias",
        postgresql_using="gin",
        postgresql_ops={"normalized": "gin_trgm_ops"},
    )
    op.drop_table("athlete_alias")
    op.drop_index(op.f("ix_affiliation_athlete_id"), table_name="affiliation")
    op.drop_table("affiliation")
    op.drop_table("sport")
    op.drop_table("organization")
    op.drop_table("athlete")
