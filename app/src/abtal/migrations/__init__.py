"""Alembic migrations, shipped inside the package so the image can run them (`abtal migrate`).

Releases are expand-only (CLAUDE.md): add tables and columns, deploy, and drop old ones in a later
release, so the previous version keeps working on the new schema during a rollout or rollback.
"""

from alembic import command
from alembic.config import Config

SCRIPT_LOCATION = "abtal:migrations"


def alembic_config(database_url: str) -> Config:
    config = Config()
    config.set_main_option("script_location", SCRIPT_LOCATION)
    # Passed as an attribute, not sqlalchemy.url, so a password with % needs no escaping.
    config.attributes["database_url"] = database_url
    return config


def upgrade(database_url: str, revision: str = "head") -> None:
    command.upgrade(alembic_config(database_url), revision)


def downgrade(database_url: str, revision: str) -> None:
    """For tests of the migrations themselves; production never downgrades."""
    command.downgrade(alembic_config(database_url), revision)
