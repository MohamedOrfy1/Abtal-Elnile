"""Async SQLAlchemy (ADR-003): one engine per process, one transaction per unit of work.

Tables are SQLAlchemy Core ``Table`` objects on the shared ``metadata`` below, which Alembic
compares against the migrations. The naming convention gives every constraint and index a
predictable name, so migrations can refer to them.
"""

from typing import Self

from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from sqlalchemy import Column, DateTime, MetaData, func, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

from abtal.platform.settings import Settings
from abtal.platform.telemetry import Telemetry

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}

metadata = MetaData(naming_convention=NAMING_CONVENTION)

UNIQUE_VIOLATION = "23505"
EXCLUSION_VIOLATION = "23P01"


def timestamps() -> list[Column[object]]:
    """``created_at`` and ``updated_at`` (domain model: every table has both)."""
    return [
        Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
        Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    ]


def violates(error: DBAPIError, sqlstate: str, constraint: str | None = None) -> bool:
    """Whether ``error`` is Postgres refusing a row for ``sqlstate`` (and that constraint)."""
    original = error.orig
    if getattr(original, "sqlstate", None) != sqlstate:
        return False
    return constraint is None or constraint in str(original)


class Database:
    def __init__(self, url: str, *, pool_size: int = 5) -> None:
        self.engine: AsyncEngine = create_async_engine(
            url, pool_size=pool_size, max_overflow=pool_size, pool_pre_ping=True
        )
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)

    @classmethod
    def from_settings(cls, settings: Settings) -> Self:
        return cls(settings.database_url.get_secret_value(), pool_size=settings.database_pool_size)

    async def ping(self) -> None:
        """Readiness check: raises unless Postgres answers a query."""
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()


def instrument(database: Database, telemetry: Telemetry) -> None:
    """Trace every query (ADR-011). Entry points only: the instrumentor works once per process."""
    SQLAlchemyInstrumentor().instrument(  # type: ignore[no-untyped-call]  # untyped upstream
        engine=database.engine.sync_engine,
        tracer_provider=telemetry.tracer_provider,
        meter_provider=telemetry.meter_provider,
    )
