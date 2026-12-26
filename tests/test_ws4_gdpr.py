"""WS-4 acceptance: GDPR right-to-erasure endpoint (OWNER-gated cascade).

``DELETE /api/v1/orgs/{org_id}`` lets an authenticated organisation ``owner``
delete their own org; Postgres ``ON DELETE CASCADE`` then removes every child
row (pipelines, suppliers, quotes, priced LVs, reports, outbox entries,
audit log, dataset artifacts and the org's users) in one transaction.

Gates verified here: unauth=401, non-owner=403, cross-org=403, owner=204
with cascade.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from app.api.auth_store import _hash_password
from app.api.routes_suppliers import _persist
from db.models import AuditLog, Organization, PipelineRun, Supplier, User
from spec.contracts.supplier import Supplier as SupplierContract
from spec.contracts.supplier import SupplierSource
from tests.test_ws2_auth import JWT_SECRET

ORG_B = None  # resolved by _seed_org_b
OWNER_EMAIL = "owner@org-b.example.com"
REVIEWER_EMAIL = "reviewer@org-b.example.com"
PASSWORD = "S3cret123!"


def _seed_org_b(db_session, *, role: str = "admin", email: str = OWNER_EMAIL):
    """A dedicated org with an owner/reviewer + supplier + pipeline + audit."""
    org = Organization(id=uuid.uuid4(), name="Org B", slug=f"org-b-{uuid.uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    user = User(
        id=f"usr_{uuid.uuid4().hex}",
        org_id=org.id,
        email=email,
        full_name="Bob",
        role=role,
        password_hash=_hash_password(PASSWORD),
        auth_version=0,
    )
    db_session.add(user)
    contract = SupplierContract(
        supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
        source=SupplierSource.MANUAL,
        name="Belgor Bau GmbH",
        email="angebote@belgor-bau.example.com",
    )
    _persist(db_session, str(org.id), contract)
    db_session.add(
        AuditLog(
            org_id=org.id,
            task_id="T10",
            agent_id="ws4",
            model="m",
            role="worker",
            event="decision",
            summary="doomed",
        )
    )
    # a pipeline row needs its tender FK; create the tender first
    from db.models import Tender

    tender = Tender(
        id=uuid.uuid4(),
        org_id=org.id,
        title="Doomed tender",
        source_file_sha="deadbeef" * 8,
        parsed_data={},
    )
    db_session.add(tender)
    db_session.flush()
    from db.models.enums import PipelineStage as DbStage

    db_session.add(
        PipelineRun(
            org_id=org.id,
            tender_id=tender.id,
            stage=DbStage.CREATED,
            state_data={"pipeline_id": "pipe_doomed"},
        )
    )
    db_session.commit()
    return str(org.id)


def _login(client, email: str = OWNER_EMAIL) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text


class TestGdprDeleteOrg:
    def test_owner_delete_cascades_everything(self, make_app, db_session):
        org_id = _seed_org_b(db_session)
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _login(client)

        resp = client.delete(f"/api/v1/orgs/{org_id}")
        assert resp.status_code == 204, resp.text

        oid = uuid.UUID(org_id)
        assert db_session.get(Organization, oid) is None
        assert db_session.scalars(select(Supplier).where(Supplier.org_id == oid)).all() == []
        assert db_session.scalars(select(AuditLog).where(AuditLog.org_id == oid)).all() == []
        assert db_session.scalars(select(User).where(User.org_id == oid)).all() == []
        assert db_session.scalars(select(PipelineRun).where(PipelineRun.org_id == oid)).all() == []

    def test_reviewer_cannot_delete(self, make_app, db_session):
        org_id = _seed_org_b(db_session, role="reviewer", email=REVIEWER_EMAIL)
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _login(client, REVIEWER_EMAIL)

        resp = client.delete(f"/api/v1/orgs/{org_id}")
        assert resp.status_code == 403
        assert db_session.get(Organization, uuid.UUID(org_id)) is not None

    def test_owner_cannot_delete_other_org(self, make_app, db_session):
        _seed_org_b(db_session)
        # register an owner in their OWN fresh org, not org B
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        client.post(
            "/api/v1/auth/register",
            json={"name": "Hans", "email": "hans@certus.example.com", "password": "Geheim123!"},
        )
        other = str(uuid.uuid4())
        resp = client.delete(f"/api/v1/orgs/{other}")
        assert resp.status_code == 403

    def test_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        assert client.delete(f"/api/v1/orgs/{uuid.uuid4()}").status_code == 401

    def test_dev_mode_anonymous_is_401(self, make_app):
        client = make_app()  # auth disabled
        assert client.delete(f"/api/v1/orgs/{uuid.uuid4()}").status_code == 401


# ---------------------------------------------------------------------------
# H1 regression: GDPR delete succeeds and cascades under a NON-OWNER RLS role.
# The prior bug only passed because tests run as the table owner (which bypasses
# RLS); the endpoint must set the tenant GUC so a non-owner can feed the cascade.
# ---------------------------------------------------------------------------

NON_OWNER_ROLE = "certus_gdpr_nonowner"


class TestGdprDeleteNonOwnerRls:
    def test_delete_cascades_under_non_owner_role(self, make_app, db_engine, db_session, tmp_path):
        from fastapi.testclient import TestClient
        from sqlalchemy import create_engine

        from app.api import create_app
        from core.persistence.config import CERTUS_TEST_DATABASE_URL
        from tests.conftest import drop_rls_role, provision_rls_role
        from tests.test_t10_orchestrator import (
            fake_rulebook_factory,
            prompt_driven_model_call,
        )

        target = _seed_org_b(db_session)

        provision_rls_role(
            db_engine,
            role=NON_OWNER_ROLE,
            password="gdpr-pass",
            privileges="SELECT, INSERT, UPDATE, DELETE",
        )
        try:
            # Non-owner sessions via startup `options -c role=` on the normal
            # authenticated connection (see tests/test_ws3_isolation.py for
            # rationale): identical RLS enforcement path without a second
            # credential set.
            non_owner_engine = create_engine(
                CERTUS_TEST_DATABASE_URL,
                connect_args={"options": f"-c role={NON_OWNER_ROLE}"},
            )
            from sqlalchemy.orm import sessionmaker

            sf = sessionmaker(bind=non_owner_engine, expire_on_commit=False, autoflush=False)
            app = create_app(
                model_call=prompt_driven_model_call,
                rulebook_call=fake_rulebook_factory(True),
                ledger_path=tmp_path / "ledger.jsonl",
                session_factory=sf,
                auth_session_factory=sf,
                jwt_secret=JWT_SECRET,
                require_auth=True,
            )
            client = TestClient(app)
            _login(client)  # users carry no RLS policy -> login crosses tenants

            resp = client.delete(f"/api/v1/orgs/{target}")
            assert resp.status_code == 204, resp.text
        finally:
            drop_rls_role(db_engine, role=NON_OWNER_ROLE)
            non_owner_engine.dispose()

        # every child row is gone (verified through the owner session)
        oid = uuid.UUID(target)
        assert db_session.get(Organization, oid) is None
        assert db_session.scalars(select(Supplier).where(Supplier.org_id == oid)).all() == []
        assert db_session.scalars(select(AuditLog).where(AuditLog.org_id == oid)).all() == []
        assert db_session.scalars(select(User).where(User.org_id == oid)).all() == []
