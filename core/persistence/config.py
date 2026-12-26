"""DB engine / session-factory configuration (Postgres, psycopg3)."""

from __future__ import annotations

import os

import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

CERTUS_DATABASE_URL = os.environ.get(
    "CERTUS_DATABASE_URL", "postgresql+psycopg://certus@localhost:5433/certus"
)
CERTUS_TEST_DATABASE_URL = os.environ.get(
    "CERTUS_TEST_DATABASE_URL", "postgresql+psycopg://certus@localhost:5433/certus_test"
)
_factory: sessionmaker[Session] | None = None


def create_engine(url: str = CERTUS_DATABASE_URL) -> sa.Engine:
    return sa.create_engine(url, pool_pre_ping=True, future=True)


def session_factory(url: str = CERTUS_DATABASE_URL) -> sessionmaker[Session]:
    return sessionmaker(bind=create_engine(url), expire_on_commit=False, autoflush=False)


def get_session_factory() -> sessionmaker[Session]:
    global _factory
    if _factory is None:
        _factory = session_factory()
    return _factory
