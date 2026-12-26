"""Phase 2 persistence tests: pipeline state round-trips through the DB.

GATE: save at stage X -> new session -> load -> verify state matches
(a simulated restart). Uses in-memory SQLite.

Also covers every persistence store (tender, quote, compliance, export,
audit) and the explicit PersistentPipeline wiring.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import db.models  # noqa: F401
from core.orchestration import Pipeline, PipelineStage
from core.orchestration.errors import HumanConfirmationRequiredError
from core.persistence.audit_store import append_audit_entry, list_audit_entries
from core.persistence.compliance_store import create_compliance_report
from core.persistence.export_store import create_export_record
from core.persistence.pipeline_store import (
    load_pipeline_state,
    save_pipeline_state,
    snapshot_state,
)
from core.persistence.quote_store import create_quote
from core.persistence.wiring import PersistenceContext, PersistentPipeline
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import (
    ComplianceReport,
    Organization,
    PipelineRun,
    PricedLV,
    PriceRequest,
    Supplier,
    Tender,
    TenderStatus,
    User,
    UserRole,
)
from db.models.enums import PipelineStage as DbPipelineStage
from db.repository import Repository
from spec.contracts.compliance import (
    ComplianceReport as ContractReport,
)
from spec.contracts.compliance import Severity, Violation
from spec.contracts.ledger import Event, LedgerEntry, Role
from spec.contracts.supplier import (
    QuoteLine,
    QuoteStatus,
)
from spec.contracts.supplier import (
    SupplierQuote as ContractQuote,
)

ROOT = Path(__file__).resolve().parents[1]
ONLV_FIXTURE = ROOT / "tests/fixtures/onlv/multi_level.onlv"


@pytest.fixture
async def engine() -> AsyncEngine:
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def org_and_tender(
    engine: AsyncEngine,
) -> tuple[Organization, Tender]:
    factory = session_factory(engine)
    async with factory() as session:
        org = await Repository(Organization, session).create(
            Organization(name="RT Bau", slug="rt-bau")
        )
        tender = await Repository(Tender, session).create(
            Tender(
                org_id=org.id,
                title="Roundtrip",
                source_file_sha="sha-roundtrip",
                status=TenderStatus.PARSED,
            )
        )
        await session.commit()
        return org, tender


async def test_snapshot_restore_roundtrip() -> None:
    """snapshot_state -> restore_state is lossless for a parsed pipeline."""
    pipeline = Pipeline(
        pipeline_id="pipe_rt_1",
        ledger_path=Path("tasks/ledger.jsonl"),
    )
    pipeline.ingest(ONLV_FIXTURE, source_document_id="doc_rt")
    pipeline.package()

    snapshot = snapshot_state(pipeline)
    restored = Pipeline(pipeline_id="pipe_rt_1", ledger_path=Path("tasks/ledger.jsonl"))
    from core.persistence.pipeline_store import restore_state

    restore_state(snapshot, restored)

    assert restored.stage is pipeline.stage
    assert restored.tender is not None
    assert restored.tender.tender_id == pipeline.tender.tender_id
    assert restored.tender.title == pipeline.tender.title
    assert len(restored.tender.positions) == len(pipeline.tender.positions)
    assert restored.package_set is not None
    assert len(restored.package_set.packages) == len(pipeline.package_set.packages)
    # Position identity survives the round trip.
    assert restored.tender.position_numbers == pipeline.tender.position_numbers


async def test_pipeline_state_roundtrips_through_db(
    engine: AsyncEngine,
    org_and_tender: tuple[Organization, Tender],
) -> None:
    """GATE: save -> new session -> load -> verify (simulated restart)."""
    org, tender = org_and_tender
    factory = session_factory(engine)

    # -- session 1: run the pipeline and persist at INGESTED -> PACKAGED ------
    async with factory() as session:
        pipeline = Pipeline(
            pipeline_id="pipe_rt_2",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        pipeline.ingest(ONLV_FIXTURE, source_document_id="doc_rt_2")
        pipeline.package()
        row = await save_pipeline_state(
            session, org_id=org.id, pipeline=pipeline, tender_id=tender.id
        )
        assert row is not None
        assert row.stage.value == "packaged"
        await session.commit()

    # -- session 2 (fresh): load and verify the state matches -----------------
    async with factory() as session:
        restored = await load_pipeline_state(
            session,
            org_id=org.id,
            pipeline_id="pipe_rt_2",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        assert restored.stage is PipelineStage.PACKAGED
        assert restored.tender is not None
        assert restored.tender.title == pipeline.tender.title
        assert restored.tender.position_numbers == pipeline.tender.position_numbers
        assert restored.package_set is not None
        assert len(restored.package_set.packages) == len(pipeline.package_set.packages)
        assert restored.pipeline_id == "pipe_rt_2"


async def test_stage_advances_and_persists(
    engine: AsyncEngine,
    org_and_tender: tuple[Organization, Tender],
) -> None:
    """Advancing the pipeline to later stages persists stage + state."""
    org, tender = org_and_tender
    factory = session_factory(engine)
    async with factory() as session:
        pipeline = Pipeline(
            pipeline_id="pipe_rt_3",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        pipeline.ingest(ONLV_FIXTURE, source_document_id="doc_rt_3")
        await save_pipeline_state(session, org_id=org.id, pipeline=pipeline, tender_id=tender.id)
        await session.commit()

    # Now advance to MATCHED and persist again (same row, upsert).
    async with factory() as session:
        pipeline.package()
        pipeline.match(
            [],  # no suppliers -> no matches, stage advances
        )
        await save_pipeline_state(session, org_id=org.id, pipeline=pipeline, tender_id=tender.id)
        await session.commit()

    async with factory() as session:
        restored = await load_pipeline_state(
            session,
            org_id=org.id,
            pipeline_id="pipe_rt_3",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        assert restored.stage is PipelineStage.MATCHED


async def test_unknown_pipeline_raises(engine: AsyncEngine) -> None:
    factory = session_factory(engine)
    async with factory() as session:
        org = await Repository(Organization, session).create(
            Organization(name="Seed", slug="seed-org")
        )
        await session.commit()
        with pytest.raises(Exception, match="no persisted pipeline state"):
            await load_pipeline_state(
                session,
                org_id=org.id,
                pipeline_id="pipe_missing",
                ledger_path=Path("tasks/ledger.jsonl"),
            )


# --------------------------------------------------------------------------
# Per-store tests (reviewer gap: quote/compliance/export/audit were untested)
# --------------------------------------------------------------------------


async def _seed_chain(
    factory: async_sessionmaker[AsyncSession],
) -> dict:
    """org + tender + pipeline + supplier + price_request + user for stores."""
    async with factory() as session:
        org = await Repository(Organization, session).create(
            Organization(name="Chain Bau", slug="chain-bau")
        )
        tender = await Repository(Tender, session).create(
            Tender(
                org_id=org.id,
                title="Chain Tender",
                source_file_sha="sha-chain",
                status=TenderStatus.PARSED,
            )
        )
        run = PipelineRun(
            org_id=org.id,
            tender_id=tender.id,
            stage=DbPipelineStage.INGESTED,
            state_data={"pipeline_id": "pipe_chain", "stage": "ingested"},
        )
        session.add(run)
        supplier = Supplier(
            org_id=org.id,
            name="Bau GmbH",
            contact_email="bau@example.com",
            trades=["Hochbau"],
        )
        session.add(supplier)
        user = User(
            org_id=org.id,
            email="estimator@example.com",
            full_name="Est",
            role=UserRole.ESTIMATOR,
        )
        session.add(user)
        # Flush so generated ids (run.id, supplier.id) are real before FKs use them.
        await session.flush()
        price_request = PriceRequest(
            org_id=org.id,
            pipeline_id=run.id,
            supplier_id=supplier.id,
            token="tok_chain_0123456789abcdef0123456789abcdef",
            disclosed_positions=["01.01.0010"],
        )
        session.add(price_request)
        await session.commit()
        return {
            "org": org,
            "tender": tender,
            "pipeline": run,
            "supplier": supplier,
            "user": user,
            "price_request": price_request,
        }


def _contract_quote() -> ContractQuote:
    """A minimal contract SupplierQuote with one QuoteLine."""
    return ContractQuote(
        request_id="req_chain",
        token="tok_chain_0123456789abcdef0123456789abcdef",
        tender_id="t-1",
        package_id="pkg-1",
        supplier_id="s-1",
        source_document_id="reply.pdf",
        status=QuoteStatus.PARSED,
        currency="EUR",
        lines=[
            QuoteLine(
                position_number="01.01.0010",
                unit_price=Decimal("12.50"),
                confidence=0.9,
            )
        ],
    )


async def test_quote_store_persists(engine: AsyncEngine) -> None:
    """create_quote mirrors the contract quote into supplier_quotes."""
    factory = session_factory(engine)
    chain = await _seed_chain(factory)
    async with factory() as session:
        row = await create_quote(
            session,
            org_id=chain["org"].id,
            quote=_contract_quote(),
            price_request_id=chain["price_request"].id,
            supplier_id=chain["supplier"].id,
            raw_artifact_sha="sha-quote",
        )
        await session.commit()
        assert row.org_id == chain["org"].id
        assert row.status.value == "parsed"
        assert row.currency == "EUR"
        assert row.raw_artifact_sha == "sha-quote"
        assert len(row.items) == 1
        assert row.items[0]["position_number"] == "01.01.0010"
        assert row.items[0]["unit_price"] == "12.50"


async def test_compliance_store_persists(engine: AsyncEngine) -> None:
    """create_compliance_report mirrors violations + computed export_blocked."""
    factory = session_factory(engine)
    chain = await _seed_chain(factory)
    # Build a PricedLV row first (compliance_reports.priced_lv_id FK).
    async with factory() as session:
        priced = PricedLV(
            org_id=chain["org"].id,
            pipeline_id=chain["pipeline"].id,
            tender_id=chain["tender"].id,
            nettosumme=Decimal("1000.00"),
        )
        session.add(priced)
        await session.flush()
        priced_id = priced.id

    report = ContractReport(
        tender_id=str(chain["tender"].id),
        subject_id="lv-1",
        subject_type="PricedLV",
        rules_run=["OENORM_KURZTEXT_TOO_LONG"],
        violations=[
            Violation(
                code="OENORM_KURZTEXT_TOO_LONG",
                severity=Severity.KO,
                message="Kurztext exceeds 200 chars",
            )
        ],
    )
    async with factory() as session:
        row = await create_compliance_report(
            session,
            org_id=chain["org"].id,
            report=report,
            priced_lv_id=priced_id,
            tender_id=chain["tender"].id,
        )
        await session.commit()
        assert row.org_id == chain["org"].id
        assert row.export_blocked is True
        assert row.rules_run == ["OENORM_KURZTEXT_TOO_LONG"]
        assert len(row.violations) == 1
        assert row.violations[0]["code"] == "OENORM_KURZTEXT_TOO_LONG"
        assert row.violations[0]["severity"] == "KO"


async def test_export_store_requires_human_approval(engine: AsyncEngine) -> None:
    """GATE: approved_by=None is refused; approved_by set persists."""
    factory = session_factory(engine)
    chain = await _seed_chain(factory)
    async with factory() as session:
        priced = PricedLV(
            org_id=chain["org"].id,
            pipeline_id=chain["pipeline"].id,
            tender_id=chain["tender"].id,
        )
        session.add(priced)
        await session.flush()
        priced_id = priced.id
        compliance = ComplianceReport(
            org_id=chain["org"].id,
            priced_lv_id=priced_id,
            tender_id=chain["tender"].id,
            export_blocked=False,
            rules_run=["OENORM"],
        )
        session.add(compliance)
        await session.flush()
        compliance_id = compliance.id

        # Refused without a human approver (the non-negotiable gate).
        with pytest.raises(HumanConfirmationRequiredError):
            await create_export_record(
                session,
                org_id=chain["org"].id,
                priced_lv_id=priced_id,
                compliance_report_id=compliance_id,
                approved_by=None,
            )

        # Persists once a human approved.
        row = await create_export_record(
            session,
            org_id=chain["org"].id,
            priced_lv_id=priced_id,
            compliance_report_id=compliance_id,
            approved_by=chain["user"].id,
            file_sha="sha-export",
        )
        await session.commit()
        assert row.approved_by == chain["user"].id
        assert row.approved_at is not None
        assert row.file_sha == "sha-export"


async def test_audit_store_append_and_list(engine: AsyncEngine) -> None:
    """append_audit_entry is append-only and queryable per org."""
    factory = session_factory(engine)
    chain = await _seed_chain(factory)
    async with factory() as session:
        row = await append_audit_entry(
            session,
            org_id=chain["org"].id,
            entry=LedgerEntry(
                task_id="T02",
                agent_id="tester",
                model="test",
                role=Role.WORKER,
                event=Event.PROGRESS,
                summary="packaged",
                decisions=["decision-x"],
            ),
        )
        await session.commit()
        assert row.task_id == "T02"

    async with factory() as session:
        rows = await list_audit_entries(session, org_id=chain["org"].id, limit=10)
        assert len(rows) == 1
        assert rows[0].event.value == "progress"
        assert rows[0].decisions == ["decision-x"]
        # Org isolation: another org sees nothing.
        other = await Repository(Organization, session).create(
            Organization(name="Other", slug="other-org")
        )
        await session.commit()
        empty = await list_audit_entries(session, org_id=other.id, limit=10)
        assert empty == []


async def test_persistent_pipeline_explicit_persist(
    engine: AsyncEngine,
    org_and_tender: tuple[Organization, Tender],
) -> None:
    """PersistentPipeline persists state + audit entry only when awaited."""
    org, tender = org_and_tender
    factory = session_factory(engine)
    title_expected: str
    async with factory() as session:
        pipe = PersistentPipeline(
            pipeline_id="pipe_persist",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        pipe.ingest(ONLV_FIXTURE, source_document_id="doc_persist")
        pipe.package()
        assert pipe.stage is PipelineStage.PACKAGED
        assert pipe.tender is not None
        title_expected = pipe.tender.title
        # Nothing written yet (explicit persistence, no fire-and-forget).
        ctx = PersistenceContext(
            session=session,
            org_id=org.id,
            tender_id=tender.id,
            audit_org_id=org.id,
        )
        await pipe.persist(ctx)
        rows = await list_audit_entries(session, org_id=org.id, limit=10)
        assert len(rows) == 2  # one entry per recorded transition

    async with factory() as session:
        restored = await load_pipeline_state(
            session,
            org_id=org.id,
            pipeline_id="pipe_persist",
            ledger_path=Path("tasks/ledger.jsonl"),
        )
        assert restored.stage is PipelineStage.PACKAGED
        assert restored.tender is not None
        assert restored.tender.title == title_expected
