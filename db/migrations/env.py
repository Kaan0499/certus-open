"""Certus Alembic environment (db/migrations).

``DATABASE_URL`` drives everything:

- ``postgresql+psycopg://...`` / ``postgresql+asyncpg://...`` -> Postgres
- ``sqlite+aiosqlite:///...``   -> local file SQLite (dev/test)

Alembic runs SYNCHRONOUS migrations, so async driver URLs are normalised to
the SYNC RUNTIME driver (psycopg 3 — ``postgresql+psycopg://``, installed by
the base runtime deps). It was previously mapped to psycopg2, which is only a
dev extra — migrations crashed with ModuleNotFoundError: psycopg2 in any
runtime-only environment (e.g. the Docker `migrate` one-shot container).
"""

from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Interpret the config file for Python logging.
# disable_existing_loggers=False is REQUIRED: run_migrations() is called from
# live processes (tests, API bootstrap) long after app loggers exist —
# fileConfig's default True would disable them and silently drop all logs.
if config.config_file_name is not None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)

from db.base import Base  # noqa: E402

target_metadata = Base.metadata


def _sync_url(url: str) -> str:
    """Map async driver URLs to the sync runtime driver Alembic runs on."""
    return url.replace("postgresql+asyncpg://", "postgresql+psycopg://").replace(
        "sqlite+aiosqlite://", "sqlite://"
    )


def _database_url() -> str:
    """Prefer the environment; fall back to the .ini placeholder."""
    return os.environ.get("DATABASE_URL") or config.get_main_option("sqlalchemy.url")


def _ensure_sqlite_parent(url: str) -> None:
    """Create the parent dir for a file-based SQLite URL (fresh-clone safety)."""
    if not url.startswith("sqlite:///"):
        return
    db_path = url.removeprefix("sqlite:///")
    if db_path in ("", ":memory:"):
        return
    parent = Path(db_path).parent
    if str(parent) not in ("", "."):
        parent.mkdir(parents=True, exist_ok=True)


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emits SQL, no live connection)."""
    url = _sync_url(_database_url())
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode against a live DB connection."""
    url = _sync_url(_database_url())
    _ensure_sqlite_parent(url)
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = url
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
