"""Phase 4 tender_notices DB model tests (in-memory SQLite)."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import db.models  # noqa: F401
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import Organization, TenderNotice
from db.models.enums import NoticeSource, ProcedureType, ThresholdType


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


async def _insert_notice(session: AsyncSession, *, notice_id: str = "TED-1", **kw) -> TenderNotice:
    defaults = {
        "notice_id": notice_id,
        "source": NoticeSource.TED,
        "source_url": "https://ted.europa.eu/123",
        "title": "Brückensanierung Wien",
        "cpv_codes": ["45221119"],
        "country": "AT",
        "estimated_value": Decimal("3800000.00"),
        "currency": "EUR",
        "deadline": datetime(2026, 8, 15, tzinfo=UTC),
        "publication_date": datetime(2026, 7, 1, tzinfo=UTC),
        "threshold_type": ThresholdType.NATIONAL,
        "procedure_type": ProcedureType.OPEN,
    }
    defaults.update(kw)
    row = TenderNotice(**defaults)
    session.add(row)
    await session.flush()
    return row


async def test_insert_and_query(session: AsyncSession) -> None:
    await _insert_notice(session)
    result = await session.execute(select(TenderNotice))
    rows = result.scalars().all()
    assert len(rows) == 1
    assert rows[0].title == "Brückensanierung Wien"
    assert rows[0].source == NoticeSource.TED
    assert rows[0].cpv_codes == ["45221119"]


async def test_global_notice_org_id_is_nullable(session: AsyncSession) -> None:
    row = await _insert_notice(session)
    assert row.org_id is None  # public/global by default


async def test_org_claimed_notice_holds_org_id(session: AsyncSession) -> None:
    org = Organization(name="Org A", slug="org-a")
    session.add(org)
    await session.flush()
    row = await _insert_notice(session, org_id=org.id)
    assert row.org_id == org.id


async def test_notice_id_unique(session: AsyncSession) -> None:
    await _insert_notice(session, notice_id="TED-DUP")
    with pytest.raises(IntegrityError):
        await _insert_notice(session, notice_id="TED-DUP")
        await session.commit()


async def test_estimate_numeric_roundtrip(session: AsyncSession) -> None:
    await _insert_notice(session, estimated_value=Decimal("1234567.89"))
    result = await session.execute(select(TenderNotice))
    row = result.scalars().one()
    assert float(row.estimated_value) == 1234567.89


async def test_ingested_at_defaults(session: AsyncSession) -> None:
    row = await _insert_notice(session)
    assert row.ingested_at is not None


async def test_persist_notices_idempotent(engine: AsyncEngine) -> None:
    """Scheduler _persist_notices inserts once and skips duplicates (and never
    writes NULL ingested_at into the NOT NULL column)."""
    from core.data_ingestion.models import TenderNotice as IngestNotice
    from core.data_ingestion.scheduler import _persist_notices

    factory = session_factory(engine)
    batch = [
        IngestNotice(
            notice_id="TED-9001",
            source=NoticeSource.TED,
            source_url="https://ted.europa.eu/9001",
            title="Bauhofsanierung Linz",
            cpv_codes=["45233120"],
            country="AT",
            estimated_value=Decimal("1500000.00"),
            currency="EUR",
            publication_date=datetime(2026, 7, 1, tzinfo=UTC),
        ),
        IngestNotice(
            notice_id="TED-9002",
            source=NoticeSource.TED,
            source_url="https://ted.europa.eu/9002",
            title="Straßenbau Salzburg",
            cpv_codes=["45233120"],
            country="AT",
            estimated_value=Decimal("800000.00"),
            currency="EUR",
            publication_date=datetime(2026, 7, 2, tzinfo=UTC),
        ),
    ]
    inserted = await _persist_notices(factory, batch)
    assert inserted == 2

    # Same batch again -> idempotent (nothing new).
    inserted_again = await _persist_notices(factory, batch)
    assert inserted_again == 0

    async with session_factory(engine)() as check_session:
        result = await check_session.execute(select(TenderNotice))
        rows = result.scalars().all()
    assert len(rows) == 2
    assert all(row.ingested_at is not None for row in rows)  # NOT NULL honored


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
