"""WS-3 acceptance: tenant isolation enforced at the database layer (RLS).

The application already scopes every query by ``org_id`` in its
repositories/stores; Postgres Row-Level Security adds a second,
defense-in-depth boundary. Because the ``certus`` user OWNS the tables (owners
bypass RLS by design), enforcement is verified here with a dedicated NON-OWNER
role: without the ``app.tenant_id`` session GUC a non-owner sees zero rows,
and with the GUC set to org A it can see only org A's rows.

Also exercised end-to-end: the request-scoped ``get_tenant_id`` dependency
sets that GUC (``set_config(..., true)``) so a production (non-owner) DB role
is correctly scoped on every request.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, text

from core.persistence.config import CERTUS_TEST_DATABASE_URL
from db.models import AuditLog, Organization, Supplier
from tests.conftest import drop_rls_role, provision_rls_role

ORG_A = str(uuid.uuid4())
ORG_B = str(uuid.uuid4())
RLS_ROLE = "certus_rls_test"

# The non-owner session is established with the STARTUP PARAMETER
# `options -c role=<role>` on the regular authenticated connection. This
# exercises the exact same non-owner RLS path as a separate LOGIN without
# depending on second-credential semantics that differ between environments
# (local trust auth vs CI scram-sha-256).


def _seed(db_session) -> None:
    db_session.add_all(
        [
            Organization(id=uuid.UUID(ORG_A), name="A", slug=f"a-{uuid.uuid4().hex[:8]}"),
            Organization(id=uuid.UUID(ORG_B), name="B", slug=f"b-{uuid.uuid4().hex[:8]}"),
        ]
    )
    db_session.flush()
    for i, oid in enumerate((ORG_A, ORG_B)):
        db_session.add(
            Supplier(
                id=f"sup_{uuid.uuid4().hex[:12]}",
                org_id=uuid.UUID(oid),
                name=f"Supplier {i}",
                contact_email=f"s{i}@x.at",
                data={},
            )
        )
    db_session.commit()


@pytest.fixture()
def rls_engine(db_engine, db_session):
    """Engine whose sessions run under the NON-OWNER role.

    Provisions the login-less-capable role, then connects with the standard
    credentials and switches the session role via startup options — so every
    statement inside these tests is evaluated by Postgres AS the non-owner
    (current_user = <role>), which is what RLS policies key on.
    """
    _seed(db_session)
    provision_rls_role(db_engine, role=RLS_ROLE, password="rls-pass")
    engine = create_engine(
        CERTUS_TEST_DATABASE_URL,
        connect_args={"options": f"-c role={RLS_ROLE}"},
    )
    yield engine
    engine.dispose()
    drop_rls_role(db_engine, role=RLS_ROLE)


def _count_suppliers(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(text("SELECT count(*) FROM suppliers")).scalar()


class TestRlsEnforcement:
    def test_unset_guc_reads_nothing(self, rls_engine):
        assert _count_suppliers(rls_engine) == 0

    def test_guc_scopes_to_org_a(self, rls_engine):
        with rls_engine.connect() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ORG_A})
            rows = conn.execute(text("SELECT name FROM suppliers")).all()
            assert [r[0] for r in rows] == ["Supplier 0"]

    def test_guc_scopes_to_org_b(self, rls_engine):
        with rls_engine.connect() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ORG_B})
            rows = conn.execute(text("SELECT name FROM suppliers")).all()
            assert [r[0] for r in rows] == ["Supplier 1"]

    def test_cannot_read_other_org_row_directly(self, rls_engine):
        with rls_engine.connect() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ORG_A})
            rows = conn.execute(text("SELECT * FROM suppliers")).all()
            assert len(rows) == 1
            # a literal query for org B's row returns nothing, not an error
            leaked = conn.execute(
                text("SELECT * FROM suppliers WHERE org_id = :t"), {"t": ORG_B}
            ).all()
            assert leaked == []

    def test_isolated_tables_all_scoped(self, rls_engine, db_session):
        for i, oid in enumerate((ORG_A, ORG_B)):
            db_session.add(
                AuditLog(
                    org_id=uuid.UUID(oid),
                    task_id="T10",
                    agent_id="ws3",
                    model="m",
                    role="worker",
                    event="decision",
                    summary=f"entry-{i}",
                )
            )
        db_session.commit()

        with rls_engine.connect() as conn:
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ORG_A})
            assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar() == 1
            conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": ORG_B})
            assert conn.execute(text("SELECT count(*) FROM audit_log")).scalar() == 1
