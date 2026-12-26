"""Phase 1 repository tests: async CRUD per model + org isolation.

Uses in-memory SQLite (aiosqlite + StaticPool). Verifies the belt-and-
suspenders tenant rule: every query requires org_id and never crosses orgs.
"""

from __future__ import annotations

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import db.models  # noqa: F401
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import (
    ArtifactType,
    AuditEvent,
    AuditLog,
    AuditRole,
    ConsentStatus,
    DatasetArtifact,
    Organization,
    PipelineRun,
    PipelineStage,
    Supplier,
    Tender,
    TenderStatus,
    User,
    UserRole,
)
from db.repository import Repository


@pytest.fixture
async def engine() -> AsyncEngine:
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def session(engine: AsyncEngine) -> AsyncSession:
    factory = session_factory(engine)
    async with factory() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def two_orgs(session: AsyncSession) -> tuple[Organization, Organization]:
    org_a = Organization(name="Org A", slug="org-a")
    org_b = Organization(name="Org B", slug="org-b")
    session.add_all([org_a, org_b])
    await session.flush()
    return org_a, org_b


async def test_organization_crud(session: AsyncSession) -> None:
    repo = Repository(Organization, session)
    org = await repo.create(Organization(name="ACME Bau", slug="acme-bau"))
    assert org.id is not None

    fetched = await repo.get(org.id)
    assert fetched is not None and fetched.slug == "acme-bau"

    await repo.update(org.id, None, name="ACME Bau GmbH")
    assert (await repo.get(org.id)).name == "ACME Bau GmbH"

    listed = await repo.list(None, limit=10)
    assert len(listed) == 1

    assert await repo.delete(org.id, None) is True
    assert await repo.get(org.id) is None


async def test_org_scoped_get_blocks_cross_tenant(
    session: AsyncSession, two_orgs: tuple[Organization, Organization]
) -> None:
    org_a, org_b = two_orgs
    user_repo = Repository(User, session)
    user_a = await user_repo.create(
        User(org_id=org_a.id, email="a@example.com", role=UserRole.ESTIMATOR)
    )
    # Cross-org read must not leak org A's row.
    assert await user_repo.get(user_a.id, org_id=org_b.id) is None
    assert await user_repo.get(user_a.id, org_id=org_a.id) is not None


async def test_org_scoped_list_isolates(
    session: AsyncSession, two_orgs: tuple[Organization, Organization]
) -> None:
    org_a, org_b = two_orgs
    tender_repo = Repository(Tender, session)
    await tender_repo.create(
        Tender(
            org_id=org_a.id,
            title="Tender A",
            source_file_sha="sha-a",
            status=TenderStatus.PARSED,
        )
    )
    await tender_repo.create(
        Tender(
            org_id=org_b.id,
            title="Tender B",
            source_file_sha="sha-b",
            status=TenderStatus.PARSED,
        )
    )
    assert [t.title for t in await tender_repo.list(org_id=org_a.id)] == ["Tender A"]
    assert [t.title for t in await tender_repo.list(org_id=org_b.id)] == ["Tender B"]
    assert await tender_repo.count(org_id=org_a.id) == 1


async def test_org_arg_missing_raises(session: AsyncSession) -> None:
    repo = Repository(Supplier, session)
    with pytest.raises(ValueError, match="org_id is required"):
        await repo.list(org_id=None)


async def test_pipeline_and_artifact_repos(
    session: AsyncSession, two_orgs: tuple[Organization, Organization]
) -> None:
    org_a, _ = two_orgs
    tender = await Repository(Tender, session).create(
        Tender(
            org_id=org_a.id,
            title="T",
            source_file_sha="sha-1",
            status=TenderStatus.PARSED,
        )
    )
    pipeline = await Repository(PipelineRun, session).create(
        PipelineRun(
            org_id=org_a.id,
            tender_id=tender.id,
            stage=PipelineStage.INGESTED,
        )
    )
    assert pipeline.stage is PipelineStage.INGESTED

    artifact = await Repository(DatasetArtifact, session).create(
        DatasetArtifact(
            org_id=org_a.id,
            artifact_type=ArtifactType.ONLV,
            file_sha="abc123",
            file_path="/tmp/a.onlv",
            consent_status=ConsentStatus.PENDING,
            version=1,
        )
    )
    assert artifact.consent_status is ConsentStatus.PENDING
    assert artifact.version == 1


async def test_audit_log_repo(
    session: AsyncSession, two_orgs: tuple[Organization, Organization]
) -> None:
    org_a, _ = two_orgs
    repo = Repository(AuditLog, session)
    entry = await repo.create(
        AuditLog(
            org_id=org_a.id,
            task_id="T10",
            agent_id="db-architect",
            model="deepseek-v4-flash",
            role=AuditRole.WORKER,
            event=AuditEvent.PROGRESS,
            summary="persisted audit entry",
            decisions=[],
            artifacts=[],
            errors=[],
            next_actions=[],
            confidence=1.0,
            citations=[],
        )
    )
    assert entry.event is AuditEvent.PROGRESS
    listed = await repo.list(org_id=org_a.id, event=AuditEvent.PROGRESS)
    assert len(listed) == 1
