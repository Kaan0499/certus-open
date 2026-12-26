"""Shared pytest fixtures for the persistence-backed test surface.

The whole suite shares one Postgres database (``CERTUS_TEST_DATABASE_URL``,
default ``certus_test``) built by ONE alembic tree (``db/migrations``).

``db_isolation`` truncates every table it finds in ``information_schema``
(TRUNCATE ... CASCADE - order-free and drift-proof: a table added by a future
migration is truncated without touching this file), then re-creates the
bootstrap organisation row so tenant-scoped tests never leak rows across
cases. Auth is database-backed and therefore isolated by the same truncation;
each ``make_app`` app gets its own JWT secret/flag combination.

WS-3/WS-4 verify RLS with dedicated NON-OWNER roles (owners bypass RLS by
design); the roles are provisioned per-test in the ws3/ws4 modules themselves
via :func:`provision_rls_role`.
"""

from __future__ import annotations

import os
import sys
import uuid
from pathlib import Path

# B4: the X-Tenant-Id dev stub is explicit opt-in (CERTUS_ALLOW_HEADER_TENANT=1,
# see app/api/deps.py). This suite deliberately exercises the dev/standalone
# header path — dozens of dev-mode cases select their org via the header — so
# the suite opts in globally. The fail-safe production default (unset) is
# covered explicitly in tests/test_tenant_header.py via monkeypatch.
os.environ.setdefault("CERTUS_ALLOW_HEADER_TENANT", "1")

# F28 (security-testing 2026-09-20): the EU-sovereignty guard
# (app/api/llm_gateway.guard_real_customer_data) fails fast at create_app()
# boot when a REAL LLM key is configured for a non-EU endpoint and no opt-in is
# set. This suite runs ONLY on synthetic/offline/recorded data (mock gateways,
# recorded transcripts — never live customer data), so it opts in globally.
# Guard semantics themselves are pinned in test_findings_regression.py
# (test_build_model_call_guards_real_data_by_default) and tests/test_p4_eu_guard.py,
# which control the variable via monkeypatch and are unaffected by this default.
os.environ.setdefault("CERTUS_ALLOW_NON_EU_REAL_DATA", "1")

# F24 (security-testing 2026-09-20): GET /metrics is token-gated
# (CERTUS_METRICS_TOKEN, falling back to CERTUS_AUTH_TOKEN). The observability
# tests (test_ws5_observability.py, test_observability.py) scrape it as part of
# their acceptance checks, so the suite sets a test token and passes it in the
# scrape helpers. Gate semantics (401 without / 200 with) are pinned in
# tests/security/test_findings_regression.py and live-probed during the
# engagement re-verification.
os.environ.setdefault("CERTUS_METRICS_TOKEN", "certus-test-metrics-token-2026")

# -- Bootstrap: this venv's editable install maps app/core/domains/spec to a
# -- different checkout, which would make the
# -- whole suite test the wrong code (ENV-1 from field validation).
# -- Eject the editable certus finder and pin repo root first. See
# -- scripts/probe_onlv.py for the same pattern.
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
for _f in list(sys.meta_path):
    if "certus_0_0_1_finder" in type(_f).__module__:
        sys.meta_path.remove(_f)

import pytest
from sqlalchemy import text

from core.persistence.config import (
    CERTUS_TEST_DATABASE_URL,
    create_engine,
    session_factory,
)
from core.persistence.migrations import run_migrations
from db.base import Base
from db.models import Organization

__all__ = [
    "bootstrap_org",
    "db_engine",
    "db_isolation",
    "db_session",
    "db_session_factory",
    "make_app",
    "provision_rls_role",
    "sync_session_factory",
]


def _truncate(engine) -> None:
    """TRUNCATE every user table (information_schema-driven) with CASCADE.

    Reading the table list from the catalogue (instead of a hardcoded
    metadata walk) makes isolation immune to schema drift: no matter which
    migration created which table, every row is gone before the next case.
    """
    stmt = text(
        """
        SELECT string_agg(format('%I.%I', schemaname, tablename), ', ')
        FROM pg_tables
        WHERE schemaname = 'public' AND tablename <> 'alembic_version'
        """
    )
    with engine.begin() as conn:
        tables = conn.execute(stmt).scalar()
        if tables:
            conn.execute(text(f"TRUNCATE TABLE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture(scope="session")
def db_engine():
    """Session-scoped engine + schema (migrations applied once)."""
    run_migrations(CERTUS_TEST_DATABASE_URL)
    engine = create_engine(CERTUS_TEST_DATABASE_URL)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def db_session_factory(db_engine):
    """A sessionmaker bound to the shared test database."""
    return session_factory(CERTUS_TEST_DATABASE_URL)


@pytest.fixture(scope="session")
def sync_session_factory(db_engine):
    """Alias of ``db_session_factory`` (auth store uses SYNC sessions)."""
    return session_factory(CERTUS_TEST_DATABASE_URL)


@pytest.fixture()
def db_isolation(db_engine):
    """Truncate everything, then restore the bootstrap organisation.

    The org row is re-created INSIDE the fixture (after truncation) so any
    test resolving the fallback tenant always finds exactly this one.
    """
    _truncate(db_engine)
    with session_factory(CERTUS_TEST_DATABASE_URL)() as session:
        org = Organization(name="Bootstrap Org", slug=f"bootstrap-{uuid.uuid4().hex[:8]}")
        session.add(org)
        session.commit()
        org_id = str(org.id)
    yield org_id
    _truncate(db_engine)


@pytest.fixture()
def bootstrap_org(db_isolation):
    """The id of the organisation re-created by ``db_isolation``."""
    return db_isolation


@pytest.fixture()
def db_session(db_engine, db_isolation):
    """A raw request-scoped session for direct repository tests."""
    with session_factory(CERTUS_TEST_DATABASE_URL)() as session:
        yield session


@pytest.fixture()
def make_app(db_session_factory, sync_session_factory, db_isolation, tmp_path):
    """Build a TestClient over the real DB-backed app (recorded model).

    Auth is fully database-backed and isolated by ``db_isolation``; each app
    receives its own jwt_secret/require_auth combination plus the bootstrap
    org id as the anonymous-dev fallback tenant.
    """

    def _make(*, passed: bool = True, jwt_secret=None, require_auth=None):
        from fastapi.testclient import TestClient

        from app.api import create_app
        from tests.test_t10_orchestrator import (
            fake_rulebook_factory,
            prompt_driven_model_call,
        )

        return TestClient(
            create_app(
                model_call=prompt_driven_model_call,
                rulebook_call=fake_rulebook_factory(passed),
                ledger_path=tmp_path / "ledger.jsonl",
                session_factory=db_session_factory,
                auth_session_factory=sync_session_factory,
                jwt_secret=jwt_secret,
                require_auth=require_auth,
                default_org_id=db_isolation,
                dataset_root=tmp_path / "datasets",
            )
        )

    return _make


def sync_auth_session_factory(tmp_path: Path):
    """An isolated DB-backed auth session factory on a tmp SQLite file.

    Standalone-app tests (datasets/intelligence) mount routers with their own
    in-memory persistence engines; their AuthStore gets this tmp-scoped
    factory so registrations never touch the shared Postgres test database.
    """
    from sqlalchemy import create_engine as sa_create_engine
    from sqlalchemy.orm import sessionmaker as _sessionmaker

    engine = sa_create_engine(
        f"sqlite:///{Path(tmp_path) / 'auth.db'}",
        connect_args={"check_same_thread": False},
    )
    import db.models  # noqa: F401

    Base.metadata.create_all(engine)
    return _sessionmaker(bind=engine, expire_on_commit=False)


def provision_rls_role(
    engine,
    *,
    role: str,
    password: str,
    privileges: str = "SELECT",
) -> None:
    """(Re-)create a NON-OWNER role with the given table privileges.

    Owners bypass Row-Level Security by design, so WS-3/WS-4 prove enforcement
    through a role like this one; drop it again with :func:`drop_rls_role`.
    """
    drop_rls_role(engine, role=role)
    with engine.begin() as conn:
        conn.execute(text(f"CREATE ROLE {role} LOGIN PASSWORD '{password}'"))
        conn.execute(text(f"GRANT USAGE ON SCHEMA public TO {role}"))
        conn.execute(text(f"GRANT {privileges} ON ALL TABLES IN SCHEMA public TO {role}"))


def drop_rls_role(engine, *, role: str) -> None:
    """Drop a previously provisioned RLS role if it exists."""
    stmt = text(
        "DO $$\n"
        "BEGIN\n"
        f"  IF EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{role}') THEN\n"
        f"    EXECUTE 'DROP OWNED BY {role}';\n"
        f"    EXECUTE 'DROP ROLE {role}';\n"
        "  END IF;\n"
        "END $$;"
    )
    with engine.begin() as conn:
        conn.execute(stmt)


# -- Third-party tender files and the Austrian standard-text libraries are not
# -- redistributed with this repository. Tests that need them are skipped unless
# -- you place the files under datasets/onlv_samples/public/ yourself.
_PUBLIC_SAMPLES = _ROOT / "datasets" / "onlv_samples" / "public"
_NEEDS_PUBLIC_SAMPLES = {
    "tests/golden/test_golden.py": ("test_real_",),
    "tests/test_t01_real_a2063.py": (
        "test_scan_reads_real_file",
        "test_scan_reports_a2063",
        "test_scan_extracts_project",
        "test_scan_currency",
        "test_scan_stichwort",
        "test_scan_positions_carry",
        "test_scan_z_marker",
        "test_real_files_",
        "test_knauf_imports",
        "test_alphanumeric_ulg_codes",
        "test_theurl_now_parses",
        "test_escalation_message_names",
    ),
    "tests/test_gaeb_real_data_units.py": ("test_",),
    "tests/test_conformance_gate.py": (
        "test_corpus_loaded",
        "test_real_standard_text",
        "test_mutated_standard_text",
        "test_flag_nonconforming_over",
    ),
    "tests/test_flag_report.py": (
        "test_auto_priced_for_standard_text",
        "test_ungrounded_always_flagged",
        "test_grounded_position_not_flagged",
    ),
}


def pytest_collection_modifyitems(config, items):
    """Skip tests whose third-party sample files are not present."""
    if _PUBLIC_SAMPLES.exists():
        return
    skip = pytest.mark.skip(reason="needs third-party sample files (not redistributed)")
    for item in items:
        rel = item.path.relative_to(_ROOT).as_posix()
        if item.name.startswith(_NEEDS_PUBLIC_SAMPLES.get(rel, ())):
            item.add_marker(skip)
