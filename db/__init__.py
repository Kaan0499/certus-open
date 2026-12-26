"""Certus persistence layer (WS-P3 / database-layer).

Packages
--------
db.engine      : async engine factory (Supabase DATABASE_URL or local SQLite/PG)
db.base        : DeclarativeBase + shared mixins (timestamps, org_id)
db.models      : SQLAlchemy models mirroring the frozen spec/contracts schemas
db.repository  : generic async repository enforcing org_id scoping in every query
db.migrations  : Alembic migrations + RLS policy SQL

Design contract
---------------
- Async throughout (SQLAlchemy 2.0 async, aiosqlite for tests, asyncpg for PG).
- ``DATABASE_URL`` switches between Supabase Postgres (production) and local
  SQLite/Postgres (dev/test).
- Row-level security is enforced by Supabase RLS (see db/migrations/rls_policies.sql)
  AND by the repository layer locally (belt-and-suspenders).
"""

__version__ = "0.1.0"
