"""DeclarativeBase, shared mixins, and portable column types.

Portability strategy (SQLite dev/tests + PostgreSQL/Supabase production)
-----------------------------------------------------------------------
- ``JsonType``:        JSONB on PostgreSQL, plain JSON elsewhere.
- ``StringArrayType``: text[] on PostgreSQL, JSON array elsewhere.
- ``sa.Uuid`` PKs:     native uuid on PostgreSQL, CHAR(32) on SQLite.
- Enums:               stored as VARCHAR + CHECK (``native_enum=False``) so the
                       same schema works on both backends without CREATE TYPE.

The repository layer (db/repository.py) enforces org_id scoping locally; RLS
(db/migrations/rls_policies.sql) enforces it in Supabase.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import JSON, ForeignKey, Text
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY
from sqlalchemy.dialects.postgresql import JSONB as PG_JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from spec.contracts.base import utc_now


class Base(DeclarativeBase):
    """Certus declarative base. Every model imports from here."""


#: JSON with a JSONB variant on PostgreSQL. Use for parsed_data, state_data,
#: priced_positions, violations, items, decisions, artifacts, errors, etc.
JsonType = JSON().with_variant(PG_JSONB(), "postgresql")

#: String array with a text[] variant on PostgreSQL. Use for trades,
#: position_ids, disclosed_positions, rules_run, unpriced_ids, cpv_codes, etc.
StringArrayType = JSON().with_variant(PG_ARRAY(Text()), "postgresql")

#: Dimension of vault embeddings (ARCHITECTURE_v3.1 D4). A fixed 384-dim
#: space keeps the schema stable across the stub embedding (hash-based,
#: deterministic, local) and a future production embedding model.
EMBEDDING_DIM = 384


class EmbeddingType(TypeDecorator):
    """Portable embedding column (ARCHITECTURE_v3.1 D3/D4 — pgvector).

    Persistence strategy:
    - The migration (``0009_v31_skeleton``) creates the column as
      ``pgvector`` ``vector(384)`` when the ``vector`` extension is available
      on the PostgreSQL server, else as JSONB (portable local PG). The
      decision lives ONLY in the migration — one source of truth for DDL.
    - The ORM side stays a plain list[float] on every backend: this
      TypeDecorator uses JSON/JSONB as its impl, which also round-trips
      through a real ``vector`` column (pgvector's text format is a JSON
      array literal; psycopg casts it implicitly). A pgvector-capable
      deployment may additionally call ``pgvector.psycopg.register_vector``
      for native binary adaptors — the Python contract is identical.

    This keeps tests green on the native (extension-less) Postgres while the
    production schema is pgvector-first — no second persistence layer (P3).
    """

    impl = JSON
    cache_ok = True

    def load_dialect_impl(self, dialect):  # type: ignore[no-untyped-def]
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_JSONB())
        return dialect.type_descriptor(JSON())

    def process_bind_param(self, value: list[float] | None, dialect) -> list[float] | None:  # type: ignore[no-untyped-def]
        if value is None:
            return None
        return [float(x) for x in value]

    def process_result_value(self, value: list[float] | None, dialect) -> list[float] | None:  # type: ignore[no-untyped-def]
        if value is None:
            return None
        return [float(x) for x in value]  # also normalises numpy arrays → list


class TimestampMixin:
    """``created_at`` on every table (UTC, set once at insert)."""

    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False, index=False)


class UpdatedAtMixin:
    """``updated_at`` maintained by the ORM on every UPDATE."""

    updated_at: Mapped[datetime] = mapped_column(default=utc_now, onupdate=utc_now, nullable=False)


class OrgScopedMixin:
    """The tenant boundary. EVERY tenant table has an ``org_id`` column.

    Every query in the repository layer filters by this column; Supabase RLS
    enforces the same rule at the database level.
    """

    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )


__all__ = [
    "EMBEDDING_DIM",
    "Base",
    "EmbeddingType",
    "JsonType",
    "OrgScopedMixin",
    "StringArrayType",
    "TimestampMixin",
    "UpdatedAtMixin",
]
