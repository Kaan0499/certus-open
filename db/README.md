# Certus Database Layer

Multi-tenant persistence for the Certus pricing pipeline. PostgreSQL
(Supabase-hosted) in production, SQLite locally; **everything is async**
(SQLAlchemy 2.0 + asyncpg / aiosqlite).

- `db/base.py` — `DeclarativeBase`, portable column types (`JsonType` →
  JSONB, `StringArrayType` → text[], UUID, enums as VARCHAR+CHECK so the
  schema runs identically on SQLite and Postgres).
- `db/models/` — ORM models (see table list below).
- `db/repository.py` — generic async CRUD that **always** filters by
  `org_id` (belt-and-suspenders tenant enforcement for local dev).
- `db/migrations/` — Alembic migrations + the reviewable RLS reference
  (`rls_policies.sql`).
- `db/engine.py` — async engine factory driven by `DATABASE_URL`.

## Connection strings

```bash
# production (Supabase)
export DATABASE_URL="postgresql+asyncpg://user:pass@host:5432/postgres"
# local dev / tests
export DATABASE_URL="sqlite+aiosqlite:///./data/certus.db"
# unset -> sqlite+aiosqlite:///./data/certus.db
```

## Migrations

Alembic migrations are synchronous (async URLs are normalised to their sync
equivalents inside `db/migrations/env.py`).

```bash
alembic upgrade head        # apply all migrations
alembic downgrade -1        # roll back one step
alembic revision --autogenerate -m "describe change"   # new migration
```

Current revisions:

| Revision | Description |
|----------|-------------|
| `0001_initial_schema` | All Phase-1 tenant tables + RLS (Postgres) |
| `0002_tender_notices` | Global public tender notices (nullable `org_id`) |

## Seeding a local dev database

```bash
export DATABASE_URL="sqlite+aiosqlite:///./data/certus.db"
alembic upgrade head
# then run the API tests to exercise the full stack:
python -m pytest tests/test_db_schema.py tests/test_db_repository.py -q
```

## Public tender notice ingestion (TED / USP / eForms)

Pull Austrian construction NOTICES from legal open-government sources only
(never DTAD/Vergabe24/ausschreibung.at — §87a UrhG):

```bash
python -m core.data_ingestion.scheduler --once          # single pass
python -m core.data_ingestion.scheduler --daily         # 24h loop (cron/Edge Function in prod)
```

- **TED API v3** (`core/data_ingestion/ted_ingest.py`): `POST
  /v3/notices/search` (GET is 405), query DSL `classification-cpv=45*`
  plus a recency clause `publication-date>=today(-365)` (default; disable
  with `recency_days=None`) so ingested market data is fresh, flat
  `notices[]` response, ISO-3 country codes (`AUT`), ~10 results/page,
  2 req/sec ToS, graceful stop on 429/403, graceful `RuntimeError` when the
  API is unreachable.
- **USP.gv.at** (`core/data_ingestion/usp_ingest.py`): STUB — no public
  API; logs "not yet implemented" and returns nothing (nice-to-have).
- **eForms parser** (`core/data_ingestion/eforms_parser.py`): namespace-
  agnostic UBL parser extracting BT-01/04/21/24/27/5141/1311/500/720 from
  any eForms (EU 2019/1780) XML.
- **Dedup** (`core/data_ingestion/dedup.py`): fuzzy key
  (authority, title, publication date, value); uncertain matches are kept
  AND flagged for manual review, never guessed.

## Dataset consent flow (GDPR/DSGVO)

Real .ONLV / supplier-reply files enter via the dataset harness
(`core/dataset/`). A file is only usable beyond the owner's own pipeline run
after **explicit consent**:

1. Upload → `dataset_artifacts` row with `consent_status=pending`, file
   stored append-only at a versioned path, `file_sha` computed.
2. User must call grant-consent (with a recorded `consent_scope`).
3. `assert_usable()` enforces the gate: labeling and split assignment refuse
   `pending` **and** `revoked` artifacts (`DatasetConsentError` → 403).
4. Re-uploads bump `version`; history is the append-only `audit_log`.

API: `POST /api/v1/orgs/{org_id}/datasets/upload`,
`POST .../datasets/{id}/consent`, `POST .../datasets/{id}/label`,
`GET .../datasets/{id}/versions`.

## Row-level security (Supabase)

Every tenant table restricts rows to `org_id = auth.jwt() ->> 'org_id'`
(the `organizations` table matches on its own `id`). `tender_notices` is the
exception: NULL-org rows are public reads, org-claimed rows are tenant data
(migration 0002). Reviewable SQL: `db/migrations/rls_policies.sql`; applied
automatically by migrations when running on PostgreSQL.

## Tables

Tenant (org-scoped): `organizations`, `users`, `suppliers`, `tenders`,
`pipelines`, `trade_packages`, `price_requests`, `supplier_quotes`,
`priced_lvs`, `compliance_reports`, `export_records`, `audit_log`,
`dataset_artifacts`. Global: `tender_notices` (nullable `org_id`).
