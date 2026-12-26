"""Phase OSINT: market intelligence tests.

Covers snapshot computation from mock data, the 9-state regional breakdown,
seasonality detection, and trending-sector growth math.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import db.models  # noqa: F401
from core.osint.market_intel import (
    AUSTRIAN_STATES,
    compute_all,
    compute_market_snapshot,
    compute_regional_breakdown,
    detect_seasonality,
    trending_sectors,
)
from core.osint.profile_builder import rebuild_all_profiles
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import AwardRecord, Entity, TenderNotice
from db.models.enums import AwardSource, EntityType, NoticeSource


@pytest.fixture
async def engine() -> AsyncEngine:
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def factory(engine: AsyncEngine):
    return session_factory(engine)


async def _contractor(session: AsyncSession, name: str = "Bau GmbH") -> Entity:
    entity = Entity(
        canonical_name=name,
        name_variants=[name],
        entity_type=EntityType.CONTRACTOR,
    )
    session.add(entity)
    await session.flush()
    return entity


async def _notice(
    session: AsyncSession,
    *,
    pub_date: date,
    cpv: list[str] | None = None,
    nuts: str | None = None,
) -> TenderNotice:
    notice = TenderNotice(
        notice_id=f"n-{uuid.uuid4()}",
        source=NoticeSource.TED,
        source_url="https://ted.europa.eu/test",
        title="Testvorhaben",
        cpv_codes=cpv or ["45210000"],
        publication_date=datetime.combine(pub_date, datetime.min.time()),
        contracting_authority={"name": "Stadt", "nuts": nuts} if nuts else None,
    )
    session.add(notice)
    await session.flush()
    return notice


async def _award(
    session: AsyncSession,
    winner,
    *,
    value: str,
    award_date: date,
    region: str = "AT13",
    cpv: list[str] | None = None,
) -> AwardRecord:
    record = AwardRecord(
        notice_id=f"aw-{uuid.uuid4()}",
        tender_title="Testvorhaben",
        cpv_codes=cpv or ["45210000"],
        winner_entity_id=winner.id,
        award_value=Decimal(value),
        currency="EUR",
        award_date=award_date,
        region=region,
        source=AwardSource.TED,
        source_url="https://ted.europa.eu/test",
        raw_data={},
    )
    session.add(record)
    await session.flush()
    return record


class TestComputeMarketSnapshot:
    async def test_snapshot_aggregates(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            c1 = await _contractor(session, "Bau Eins GmbH")
            c2 = await _contractor(session, "Bau Zwei GmbH")
            await _notice(session, pub_date=today - timedelta(days=10))
            await _notice(session, pub_date=today - timedelta(days=5))
            await _award(session, c1, value="100000", award_date=today - timedelta(days=8))
            await _award(session, c1, value="200000", award_date=today - timedelta(days=4))
            await _award(session, c2, value="300000", award_date=today - timedelta(days=2))
            await session.commit()

        async with factory() as session:
            snapshot = await compute_market_snapshot(
                session,
                period_start=today - timedelta(days=30),
                period_end=today,
                cpv_prefix="45",
            )
            await session.commit()
            assert snapshot.total_notices == 2
            assert snapshot.total_awards == 3
            assert snapshot.total_award_value == Decimal("600000.00")
            assert snapshot.avg_award_value == Decimal("200000.00")
            assert snapshot.unique_contractors == 2
            assert snapshot.unique_authorities == 0
            assert len(snapshot.top_contractors) == 2
            # Bau Zwei (300k) is the largest winner.
            assert snapshot.top_contractors[0]["value"] == 300000.0

    async def test_snapshot_filters_region_and_cpv(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            c1 = await _contractor(session)
            await _award(
                session,
                c1,
                value="100000",
                award_date=today,
                region="AT13",
                cpv=["45210000"],
            )
            await _award(
                session,
                c1,
                value="50000",
                award_date=today,
                region="AT22",
                cpv=["45310000"],
            )
            await session.commit()

        async with factory() as session:
            snapshot = await compute_market_snapshot(
                session,
                period_start=today - timedelta(days=10),
                period_end=today,
                region="AT13",
                cpv_prefix="452",
            )
            await session.commit()
            assert snapshot.total_awards == 1
            assert snapshot.total_award_value == Decimal("100000.00")

    async def test_snapshot_no_data(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            snapshot = await compute_market_snapshot(
                session,
                period_start=today - timedelta(days=10),
                period_end=today,
            )
            await session.commit()
            assert snapshot.total_notices == 0
            assert snapshot.total_awards == 0
            assert snapshot.total_award_value is None


class TestRegionalBreakdown:
    async def test_produces_9_austrian_states(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            c = await _contractor(session)
            await _award(session, c, value="100000", award_date=today, region="AT13")
            await session.commit()

        snapshots = await compute_regional_breakdown(factory)
        assert len(snapshots) == 9
        assert len(AUSTRIAN_STATES) == 9
        regions = {s.region for s in snapshots}
        assert regions == set(AUSTRIAN_STATES.values())
        by_region = {s.region: s for s in snapshots}
        assert by_region["AT13"].total_awards == 1
        assert by_region["AT22"].total_awards == 0


class TestSeasonality:
    async def test_detects_pattern(self, factory) -> None:
        # Anchor mid-month: "today - 1/-2 days" must stay inside the CURRENT
        # calendar month for the assertions below (on the 1st of a month they
        # would otherwise silently land in the previous month's bucket).
        today = date.today().replace(day=15)
        async with factory() as session:
            # Two notices in the current month, none elsewhere.
            await _notice(session, pub_date=today - timedelta(days=1))
            await _notice(session, pub_date=today - timedelta(days=2))
            await session.commit()

        result = await detect_seasonality(factory, years=1)
        assert result["peak"] is not None
        assert result["trough"] is not None
        month_avgs = result["monthly_averages"]
        assert month_avgs, "expected monthly averages"
        current_month = f"{today.month:02d}"
        assert month_avgs.get(current_month, 0) >= 1
        # Only one month has data -> peak and trough are the same month.
        assert result["peak"] == f"month-{current_month}"

    async def test_no_data(self, factory) -> None:
        result = await detect_seasonality(factory, years=1)
        assert result["monthly_averages"] == {}
        assert result["peak"] is None


class TestTrendingSectors:
    async def test_computes_growth(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            c = await _contractor(session)
            # Prior period: 1 electrical award. Current: 3.
            await _award(
                session,
                c,
                value="1000",
                award_date=today - timedelta(days=200),
                cpv=["45310000"],
            )
            for offset in (1, 5, 10):
                await _award(
                    session,
                    c,
                    value="1000",
                    award_date=today - timedelta(days=offset),
                    cpv=["45310000"],
                )
            await session.commit()

        trends = await trending_sectors(factory, months=6)
        assert trends, "expected at least one trending sector"
        electrical = next(t for t in trends if t["cpv_prefix"] == "4531")
        assert electrical["current_count"] == 3
        assert electrical["prior_count"] == 1
        assert electrical["change_pct"] == 200.0  # 3 vs 1 -> +200%

    async def test_empty_db(self, factory) -> None:
        assert await trending_sectors(factory, months=6) == []


class TestComputeAll:
    async def test_report_shape(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            c = await _contractor(session)
            await _notice(session, pub_date=today)
            await _award(session, c, value="100000", award_date=today)
            await session.commit()
            await rebuild_all_profiles(factory)

        report = await compute_all(factory)
        assert report["overview"]["notices"] >= 1
        assert report["overview"]["awards"] >= 1
        assert report["overview"]["value"] == 100000.0
        assert report["overview"]["regions"] == 9
        assert "seasonality" in report
        assert "trending_sectors" in report
