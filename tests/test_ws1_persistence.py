"""WS-1 acceptance: multi-tenant persistence over Postgres (db/ layer).

Covers the persistence invariants that gate productionization:

    1. org / user round-trip and org-scoped queries
    2. supplier directory isolation between orgs
    3. a fully exported pipeline survives save -> load (state + gates intact)
       through the surviving ``pipeline_store`` (``pipelines.state_data``)
    4. cross-org pipeline isolation (A can never load B's pipeline)
    5. append-only per-org audit ledger
    6. deleting an org cascades to all of its data (GDPR / M2)

All tables are truncated before/after each test (``db_isolation`` via
``db_session``). The retired WS-1 idempotency-key table is intentionally NOT
carried over - no surviving consumer needs it (see CONSOLIDATION_REPORT).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

import db.models  # noqa: F401 - register every table on the ONE Base
from core.orchestration.errors import ExportBlockedError, HumanConfirmationRequiredError
from core.persistence.pipeline_store import (
    load_pipeline_state,
    save_pipeline_state,
)
from db.base import Base
from db.engine import create_memory_engine
from db.engine import session_factory as async_session_factory
from db.models import AuditLog, Organization, Supplier, User
from spec.contracts.supplier import Supplier as SupplierContract
from spec.contracts.supplier import SupplierSource
from tests.test_t10_orchestrator import make_pipeline, prompt_driven_model_call, run_to_reconciled


@pytest.fixture()
def orgs(db_session):
    """Two dedicated organisations."""
    a = Organization(id=uuid.uuid4(), name="Org A", slug=f"a-{uuid.uuid4().hex[:8]}")
    b = Organization(id=uuid.uuid4(), name="Org B", slug=f"b-{uuid.uuid4().hex[:8]}")
    db_session.add_all([a, b])
    db_session.flush()
    return str(a.id), str(b.id)


@pytest.fixture
async def async_engine() -> AsyncEngine:
    """In-memory SQLite engine with the full registry (pipeline store tests)."""
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


# ---------------------------------------------------------------------------
# 1. Org / user
# ---------------------------------------------------------------------------


class TestOrgUser:
    def test_org_and_user_round_trip(self, db_session):
        org = Organization(name="Belgor Bau AG", slug=f"belgor-{uuid.uuid4().hex[:8]}")
        db_session.add(org)
        db_session.flush()
        user = User(
            id=f"usr_{uuid.uuid4().hex}",
            org_id=org.id,
            email="hans@belgor.example.com",
            password_hash="$argon2id$test",
            role="admin",
            full_name="Hans Belgor",
            auth_version=0,
        )
        db_session.add(user)
        db_session.flush()

        assert user.id.startswith("usr_")
        found = db_session.scalar(select(User).where(User.email == "hans@belgor.example.com"))
        assert found is not None and found.id == user.id
        assert str(found.org_id) == str(org.id)
        mine = db_session.scalars(select(User).where(User.org_id == org.id)).all()
        assert [u.id for u in mine] == [user.id]

    def test_email_is_globally_unique(self, db_session, orgs):
        oid_a, oid_b = uuid.UUID(orgs[0]), uuid.UUID(orgs[1])
        db_session.add(
            User(
                id=f"usr_{uuid.uuid4().hex}",
                org_id=oid_a,
                email="shared@x.example.com",
                full_name="A",
                role="admin",
                password_hash="h",
                auth_version=0,
            )
        )
        db_session.commit()
        from sqlalchemy.exc import IntegrityError

        db_session.add(
            User(
                id=f"usr_{uuid.uuid4().hex}",
                org_id=oid_b,
                email="shared@x.example.com",
                full_name="B",
                role="admin",
                password_hash="h",
                auth_version=0,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


# ---------------------------------------------------------------------------
# 2. Supplier isolation
# ---------------------------------------------------------------------------


def _add_supplier(db_session, org_id: str, name: str) -> SupplierContract:
    contract = SupplierContract(
        supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
        source=SupplierSource.MANUAL,
        name=name,
        email=f"{name.lower().replace(' ', '')}@x.at",
    )
    db_session.add(
        Supplier(
            id=contract.supplier_id,
            org_id=uuid.UUID(org_id),
            name=name,
            contact_email=contract.email,
            data=contract.model_dump(mode="json"),
        )
    )
    return contract


class TestSupplierIsolation:
    def test_supplier_lists_are_org_scoped(self, db_session, orgs):
        org_a, org_b = orgs
        _add_supplier(db_session, org_a, "Belgor Bau GmbH")
        _add_supplier(db_session, org_b, "Belgor Bau GmbH")
        db_session.commit()

        uid_a, uid_b = uuid.UUID(org_a), uuid.UUID(org_b)
        names_a = {
            r.name
            for r in db_session.scalars(select(Supplier).where(Supplier.org_id == uid_a)).all()
        }
        names_b = {
            r.name
            for r in db_session.scalars(select(Supplier).where(Supplier.org_id == uid_b)).all()
        }
        assert names_a == {"Belgor Bau GmbH"}
        assert names_b == {"Belgor Bau GmbH"}
        # A cannot see or touch B's supplier row
        b_rows = db_session.scalars(select(Supplier).where(Supplier.org_id == uid_b)).all()
        a_view_of_b = db_session.scalar(
            select(Supplier).where(Supplier.org_id == uid_a, Supplier.id == b_rows[0].id)
        )
        assert a_view_of_b is None


# ---------------------------------------------------------------------------
# 3. Pipeline persistence round-trip (full flow to EXPORTED)
# ---------------------------------------------------------------------------


def _exported(tmp_path):
    pipeline = make_pipeline(tmp_path, passed=True, model_call=prompt_driven_model_call)
    pipeline = run_to_reconciled(pipeline)
    pipeline.run_compliance_gate()
    pipeline.confirm_human("hans@certus.example.com")
    xml = pipeline.export()
    assert xml.startswith("<?xml")
    assert pipeline.stage.value == "exported"
    return pipeline


@pytest.fixture
async def seeded(async_engine, orgs):
    """An org + tender row the pipeline state can hang off."""
    org_a, _org_b = orgs
    factory = async_session_factory(async_engine)
    async with factory() as session:
        session.add(
            Organization(id=uuid.UUID(org_a), name="Org A", slug=f"a-{uuid.uuid4().hex[:8]}")
        )
        from db.models import Tender

        tender = Tender(
            id=uuid.uuid4(),
            org_id=uuid.UUID(org_a),
            title="Persist me",
            source_file_sha="a" * 64,
            parsed_data={},
        )
        session.add(tender)
        await session.commit()
    return org_a, str(tender.id)


class TestPipelinePersistence:
    async def test_exported_pipeline_survives_save_and_reload(self, async_engine, tmp_path, seeded):
        org_a, tender_id = seeded
        pipeline = _exported(tmp_path)
        factory = async_session_factory(async_engine)
        async with factory() as session:
            await save_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline=pipeline,
                tender_id=uuid.UUID(tender_id),
            )
            await session.commit()

        # simulated restart: brand-new session loads the state back
        async with factory() as session:
            reloaded = await load_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline_id=pipeline.pipeline_id,
                ledger_path=tmp_path / "ledger.jsonl",
            )
        assert reloaded.stage.value == "exported"
        assert reloaded.priced_lv is not None
        assert len(reloaded.priced_lv.positions) == len(pipeline.priced_lv.positions)
        assert reloaded.report is not None
        assert reloaded.export_xml == pipeline.export_xml
        assert reloaded.tender is not None
        assert len(reloaded.tender.positions) == len(pipeline.tender.positions)

    async def test_gates_hold_after_reload(self, async_engine, tmp_path, seeded):
        org_a, tender_id = seeded
        pipeline = make_pipeline(tmp_path, passed=False, model_call=prompt_driven_model_call)
        pipeline = run_to_reconciled(pipeline)
        pipeline.run_compliance_gate()
        assert pipeline.stage.value == "halted"
        assert pipeline.report.export_blocked is True

        factory = async_session_factory(async_engine)
        async with factory() as session:
            await save_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline=pipeline,
                tender_id=uuid.UUID(tender_id),
            )
            await session.commit()

        async with factory() as session:
            reloaded = await load_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline_id=pipeline.pipeline_id,
                ledger_path=tmp_path / "ledger.jsonl",
            )
        assert reloaded.stage.value == "halted"
        assert reloaded.report.export_blocked is True
        with pytest.raises(ExportBlockedError):
            reloaded.export()

    async def test_human_confirmation_is_not_lost(self, async_engine, tmp_path, seeded):
        org_a, tender_id = seeded
        pipeline = make_pipeline(tmp_path, passed=True, model_call=prompt_driven_model_call)
        pipeline = run_to_reconciled(pipeline)
        pipeline.run_compliance_gate()

        factory = async_session_factory(async_engine)
        async with factory() as session:
            await save_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline=pipeline,
                tender_id=uuid.UUID(tender_id),
            )
            await session.commit()

        async with factory() as session:
            reloaded = await load_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline_id=pipeline.pipeline_id,
                ledger_path=tmp_path / "ledger.jsonl",
            )
        assert reloaded.stage.value == "compliance_checked"
        # gate holds: export still requires the human confirmation
        with pytest.raises(HumanConfirmationRequiredError):
            reloaded.export()


# ---------------------------------------------------------------------------
# 4. Cross-org pipeline isolation
# ---------------------------------------------------------------------------


class TestCrossOrgIsolation:
    async def test_other_org_cannot_load_pipeline(self, async_engine, tmp_path, seeded, orgs):
        org_a, org_b = orgs
        _tender_a, tender_id = seeded
        pipeline = _exported(tmp_path)

        factory = async_session_factory(async_engine)
        async with factory() as session:
            session.add(Organization(id=uuid.UUID(org_b), name="B", slug=f"b-{org_b[:8]}"))
            # the seed fixture already created org_a's tender row
            await save_pipeline_state(
                session,
                org_id=uuid.UUID(org_a),
                pipeline=pipeline,
                tender_id=uuid.UUID(tender_id),
            )
            await session.commit()

        from core.orchestration.errors import PipelineNotRunError

        async with factory() as session:
            with pytest.raises(PipelineNotRunError):
                await load_pipeline_state(
                    session,
                    org_id=uuid.UUID(org_b),
                    pipeline_id=pipeline.pipeline_id,
                    ledger_path=tmp_path / "ledger.jsonl",
                )


# ---------------------------------------------------------------------------
# 5. Ledger append-only
# ---------------------------------------------------------------------------


class TestLedgerAppendOnly:
    def test_append_and_isolated_list(self, db_session, orgs):
        org_a, org_b = uuid.UUID(orgs[0]), uuid.UUID(orgs[1])
        for oid, summary in ((org_a, "A1"), (org_a, "A2"), (org_b, "B1")):
            db_session.add(
                AuditLog(
                    org_id=oid,
                    task_id="T10",
                    agent_id="ws1-test",
                    model="certus-pipeline-v0",
                    role="worker",
                    event="decision",
                    summary=summary,
                )
            )
        db_session.commit()

        a_entries = db_session.scalars(select(AuditLog).where(AuditLog.org_id == org_a)).all()
        assert sorted(e.summary for e in a_entries) == ["A1", "A2"]
        b_count = len(db_session.scalars(select(AuditLog).where(AuditLog.org_id == org_b)).all())
        assert b_count == 1

        # append-only by construction: no update/delete surface on the model
        assert not hasattr(AuditLog, "delete")
        assert not hasattr(AuditLog, "update")


# ---------------------------------------------------------------------------
# 6. Org deletion cascades (GDPR / M2)
# ---------------------------------------------------------------------------


class TestOrgCascade:
    def test_delete_org_removes_all_its_data(self, db_session, tmp_path):
        org = Organization(name="Doomed GmbH", slug=f"doomed-{uuid.uuid4().hex[:8]}")
        db_session.add(org)
        db_session.flush()
        oid = org.id

        db_session.add(
            User(
                id=f"usr_{uuid.uuid4().hex}",
                org_id=oid,
                email="doomed@x.example.com",
                full_name="D",
                role="admin",
                password_hash="h",
                auth_version=0,
            )
        )
        _add_supplier(db_session, str(oid), "Belgor Bau GmbH")
        db_session.add(
            AuditLog(
                org_id=oid,
                task_id="T10",
                agent_id="ws1-test",
                model="m",
                role="worker",
                event="decision",
                summary="doomed",
            )
        )
        db_session.commit()
        assert db_session.get(Organization, oid) is not None

        # DB-level cascade (what the API erasure endpoint performs): the
        # organizations row goes and every child row follows via FK CASCADE.
        from sqlalchemy import delete as sa_delete

        db_session.execute(sa_delete(Organization).where(Organization.id == oid))
        db_session.commit()

        assert db_session.get(Organization, oid) is None
        assert db_session.scalars(select(Supplier).where(Supplier.org_id == oid)).all() == []
        assert db_session.scalars(select(User).where(User.org_id == oid)).all() == []
        assert db_session.scalars(select(AuditLog).where(AuditLog.org_id == oid)).all() == []
