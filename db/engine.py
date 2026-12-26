"""Async engine factory: Supabase DATABASE_URL or local SQLite/Postgres.

``DATABASE_URL`` drives everything (like the alembic scaffold):

- ``postgresql+asyncpg://...``  -> Supabase/Postgres (production)
- ``sqlite+aiosqlite:///...``   -> local file SQLite (dev)
- unset                          -> ``sqlite+aiosqlite:///./data/certus.db``

Tests use ``create_memory_engine`` (shared in-memory SQLite via StaticPool).
"""

from __future__ import annotations

import os
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

DEFAULT_LOCAL_URL = "sqlite+aiosqlite:///./data/certus.db"


def build_database_url() -> str:
    """Read ``DATABASE_URL``; fall back to a local SQLite file."""
    return os.environ.get("DATABASE_URL", "").strip() or DEFAULT_LOCAL_URL


def create_engine(url: str | None = None) -> AsyncEngine:
    """Create the async engine from ``DATABASE_URL`` (or an explicit URL).

    For file-based SQLite, the parent directory is created on demand so a
    fresh clone can just run migrations without manual setup.
    """
    url = (url or build_database_url()).strip()
    if url.startswith("sqlite+aiosqlite:///"):
        db_path = url.removeprefix("sqlite+aiosqlite:///")
        if db_path and db_path != ":memory:":
            parent = Path(db_path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
    return create_async_engine(url, echo=False, pool_pre_ping=True)


def create_memory_engine() -> AsyncEngine:
    """In-memory SQLite engine shared across connections (for tests)."""
    from sqlalchemy.pool import StaticPool

    return create_async_engine(
        "sqlite+aiosqlite://",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )


def session_factory(engine: AsyncEngine | None = None) -> async_sessionmaker[AsyncSession]:
    """Async session factory bound to ``engine`` (or the env-configured one)."""
    return async_sessionmaker(
        create_engine() if engine is None else engine,
        expire_on_commit=False,
    )


@asynccontextmanager
async def session_scope(
    engine: AsyncEngine | None = None,
) -> AsyncGenerator[AsyncSession, None]:
    """Transactional session scope: commit on success, rollback on error."""
    factory = session_factory(engine)
    async with factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


__all__ = [
    "DEFAULT_LOCAL_URL",
    "build_database_url",
    "create_engine",
    "create_memory_engine",
    "session_factory",
    "session_scope",
]
