"""Async SQLAlchemy (ADR-003): one engine per process, one transaction per unit of work.

Tables are SQLAlchemy Core ``Table`` objects on the shared ``metadata`` below, which Alembic
compares against the migrations. The naming convention gives every constraint and index a
predictable name, so migrations can refer to them.
"""

from typing import Self

from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from sqlalchemy import MetaData, text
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
