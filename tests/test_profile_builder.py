"""Phase OSINT: contractor profile builder + intelligence query tests.

Covers profile computation from mock award records, quarterly aggregation,
active/inactive classification, the trend window, and the read-side queries
(competitors_for_tender, contractors_in_region, top_contractors,
market_share_estimate).
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import db.models  # noqa: F401
from core.osint.profile_builder import (
    _last_8_quarters,
    _quarter_key,
    _trend_label,
    build_contractor_profile,
    rebuild_all_profiles,
)
from core.osint.queries import (
    competitors_for_tender,
    contractors_in_region,
    market_share_estimate,
    top_contractors,
)
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import AwardRecord, ContractorProfile, Entity
from db.models.enums import AwardSource, EntityType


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


async def _make_contractor(session: AsyncSession, name: str = "Bau GmbH") -> Entity:
    entity = Entity(
        canonical_name=name,
        name_variants=[name],
        entity_type=EntityType.CONTRACTOR,
    )
    session.add(entity)
    await session.flush()
    return entity


async def _make_authority(session: AsyncSession, name: str = "Stadt Wien") -> Entity:
    authority = Entity(
        canonical_name=name,
        name_variants=[name],
        entity_type=EntityType.AUTHORITY,
    )
    session.add(authority)
    await session.flush()
    return authority


async def _award(
    session: AsyncSession,
    winner,
    *,
    value: str,
    award_date: date,
    region: str = "AT13",
    cpv: list[str] | None = None,
    authority=None,
    notice_id: str | None = None,
) -> AwardRecord:
    record = AwardRecord(
        notice_id=notice_id or f"n-{uuid.uuid4()}",
        tender_title="Testvorhaben",
        cpv_codes=cpv or ["45210000"],
        contracting_authority_entity_id=(authority.id if authority else None),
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


class TestHelpers:
    def test_quarter_key(self) -> None:
        assert _quarter_key(date(2025, 1, 15)) == (2025, 1)
        assert _quarter_key(date(2025, 4, 1)) == (2025, 2)
        assert _quarter_key(date(2025, 12, 31)) == (2025, 4)

    def test_last_8_quarters_rolls_year(self) -> None:
        keys = _last_8_quarters(date(2025, 1, 1))
        assert len(keys) == 8
        assert keys[-1] == (2025, 1)
        assert keys[0] == (2023, 2)  # 8 quarters back

    def test_trend_label(self) -> None:
        assert _trend_label(Decimal(120000), Decimal(100000)) == "rising"
        assert _trend_label(Decimal(80000), Decimal(100000)) == "falling"
        assert _trend_label(Decimal(105000), Decimal(100000)) == "stable"
        assert _trend_label(None, Decimal(100000)) == "insufficient_data"


class TestBuildContractorProfile:
    async def test_profile_from_awards(self, factory) -> None:
        async with factory() as session:
            contractor = await _make_contractor(session)
            authority = await _make_authority(session)
            await _award(
                session,
                contractor,
                value="100000.00",
                award_date=date.today() - timedelta(days=30),
                region="AT13",
                cpv=["45210000"],
                authority=authority,
            )
            await _award(
                session,
                contractor,
                value="200000.00",
                award_date=date.today() - timedelta(days=60),
                region="AT22",
                cpv=["45210000", "45310000"],
                authority=authority,
            )
            await session.commit()

        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            profile = await build_contractor_profile(session, entity.id)
            await session.commit()
            assert profile is not None
            assert profile.total_awards == 2
            assert profile.total_award_value == Decimal("300000.00")
            assert profile.avg_contract_value == Decimal("150000.00")
            assert profile.median_contract_value == Decimal("150000.00")
            assert set(profile.active_regions) == {"AT13", "AT22"}
            assert "45210000" in profile.active_cpv_codes
            assert profile.is_active is True
            assert profile.awards_last_12m == 2
            assert profile.value_last_12m == Decimal("300000.00")
            data = profile.profile_data
            assert data["average_award_value_trend"] in (
                "rising",
                "falling",
                "stable",
                "insufficient_data",
            )
            assert len(data["quarterly_award_counts"]) == 8
            assert data["top_authorities"][0]["name"] == "Stadt Wien"

    async def test_zero_value_awards_store_zero_not_null(self, factory) -> None:
        # A contractor with only zero-value awards must store 0.00, not NULL
        # (falsy-Decimal guard regression test).
        async with factory() as session:
            contractor = await _make_contractor(session)
            await _award(session, contractor, value="0.00", award_date=date.today())
            await session.commit()

        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            profile = await build_contractor_profile(session, entity.id)
            await session.commit()
            assert profile.total_award_value == Decimal("0.00")
            assert profile.avg_contract_value == Decimal("0.00")

    async def test_quarterly_aggregation_correctness(self, factory) -> None:
        today = date.today()
        async with factory() as session:
            contractor = await _make_contractor(session)
            # Two awards in the same quarter -> one bucket, correct count.
            q = _quarter_key(today)
            d1 = date(today.year, (q[1] - 1) * 3 + 1, 15)
            d2 = d1 + timedelta(days=5)
            await _award(session, contractor, value="50000", award_date=d1)
            await _award(session, contractor, value="70000", award_date=d2)
            await session.commit()

        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            profile = await build_contractor_profile(session, entity.id)
            await session.commit()
            label = f"{q[0]}-Q{q[1]}"
            assert profile.profile_data["quarterly_award_counts"][label] == 2
            assert profile.profile_data["quarterly_award_values"][label] == "120000.00"

    async def test_inactive_when_no_recent_awards(self, factory) -> None:
        async with factory() as session:
            contractor = await _make_contractor(session)
            await _award(
                session,
                contractor,
                value="50000",
                award_date=date.today() - timedelta(days=400),
            )
            await session.commit()

        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            profile = await build_contractor_profile(session, entity.id)
            await session.commit()
            assert profile.is_active is False
            assert profile.awards_last_12m == 0

    async def test_upsert_updates_existing_profile(self, factory) -> None:
        async with factory() as session:
            contractor = await _make_contractor(session)
            await _award(session, contractor, value="50000", award_date=date.today())
            await session.commit()

        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            await build_contractor_profile(session, entity.id)
            await session.commit()

        # Second award, rebuild -> same profile row, updated totals.
        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            await _award(
                session,
                entity,
                value="150000",
                award_date=date.today() - timedelta(days=10),
            )
            await session.commit()
        async with factory() as session:
            entity = (
                (
                    await session.execute(
                        select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
                    )
                )
                .scalars()
                .one()
            )
            profile = await build_contractor_profile(session, entity.id)
            await session.commit()
            assert profile.total_awards == 2
            assert profile.total_award_value == Decimal("200000.00")
            profiles = (await session.execute(select(ContractorProfile))).scalars().all()
            assert len(profiles) == 1  # upsert, not duplicate

    async def test_unknown_entity_returns_none(self, factory) -> None:
        async with factory() as session:
            profile = await build_contractor_profile(session, uuid.uuid4())
            assert profile is None

    async def test_rebuild_all_reports_active_inactive(self, factory) -> None:
        async with factory() as session:
            active = await _make_contractor(session, "Aktiv GmbH")
            inactive = await _make_contractor(session, "Inaktiv GmbH")
            await _award(session, active, value="100000", award_date=date.today())
            await _award(
                session,
                inactive,
                value="100000",
                award_date=date.today() - timedelta(days=500),
            )
            await session.commit()

        report = await rebuild_all_profiles(factory)
        assert report["total_profiles"] == 2
        assert report["active"] == 1
        assert report["inactive"] == 1
        assert report["entities_skipped"] == 0


class TestQueries:
    async def _seed(self, factory) -> tuple:
        async with factory() as session:
            a = await _make_contractor(session, "Elektro Wien GmbH")
            b = await _make_contractor(session, "Bau Graz GmbH")
            c = await _make_contractor(session, "Sanitär GmbH")
            await _award(
                session,
                a,
                value="100000",
                award_date=date.today() - timedelta(days=20),
                region="AT13",
                cpv=["45310000"],
            )
            await _award(
                session,
                a,
                value="90000",
                award_date=date.today() - timedelta(days=40),
                region="AT13",
                cpv=["45310000"],
            )
            await _award(
                session,
                b,
                value="300000",
                award_date=date.today() - timedelta(days=60),
                region="AT22",
                cpv=["45210000"],
            )
            await _award(
                session,
                c,
                value="50000",
                award_date=date.today() - timedelta(days=500),
                region="AT13",
                cpv=["45400000"],
            )
            await session.commit()
            # Build profiles so the queries have data.
            await rebuild_all_profiles(factory)
            return a, b, c

    async def test_competitors_for_tender_ranks_relevant(self, factory) -> None:
        await self._seed(factory)
        results = await competitors_for_tender(
            factory, cpv_codes=["45310000"], region="AT13", limit=10
        )
        assert results, "expected at least one competitor"
        # Only the electrical contractor shares CPV 4531 -> only she qualifies,
        # and she is active in the queried region.
        assert len(results) == 1
        top = results[0]
        assert top["name"] == "Elektro Wien GmbH"
        assert top["relevance_score"] == 11
        # 2 exact CPV + 2 region + 2 active (won in the last 12m)
        # + 1 recent-depth (2 wins in the 12m window) + 4 dominant share
        # (she holds 100% of the AT13/4531 segment volume over 24m).
        assert top["awards_last_12m"] == 2
        assert top["segment_share"] == 1.0

    async def test_competitors_value_band_bonus(self, factory) -> None:
        await self._seed(factory)
        results = await competitors_for_tender(
            factory,
            cpv_codes=["45310000"],
            region="AT13",
            value_min=Decimal(50000),
            value_max=Decimal(150000),
            limit=10,
        )
        assert len(results) == 1
        # Exact(2) + region(2) + in-band(1) + active(2) + depth(1)
        # + dominant share(4).
        assert results[0]["relevance_score"] == 12

    async def test_competitors_recency_bonus(self, factory) -> None:
        # Two contractors in the same segment/region; one won recently, the
        # other's last award is 15 months old (still inside the 24m share
        # window, so both get share points). The active one must rank first
        # with the +2/+1 recency points, the inactive one without them.
        async with factory() as session:
            active = await _make_contractor(session, "Aktiv Bau GmbH")
            stale = await _make_contractor(session, "Ehemalig Bau GmbH")
            await _award(
                session,
                active,
                value="100000",
                award_date=date.today() - timedelta(days=30),
                region="AT13",
                cpv=["45310000"],
            )
            await _award(
                session,
                stale,
                value="100000",
                award_date=date.today() - timedelta(days=450),
                region="AT13",
                cpv=["45310000"],
            )
            await session.commit()
            await rebuild_all_profiles(factory)

        results = await competitors_for_tender(
            factory, cpv_codes=["45310000"], region="AT13", limit=10
        )
        assert results[0]["name"] == "Aktiv Bau GmbH"
        by_name = {r["name"]: r for r in results}
        # Active: 2 exact + 2 region + 2 active + 0 depth (1 win in 12m)
        # + 4 share (50% of the segment). Stale: same without the +2.
        assert by_name["Aktiv Bau GmbH"]["relevance_score"] == 10
        assert by_name["Ehemalig Bau GmbH"]["relevance_score"] == 8
        assert by_name["Aktiv Bau GmbH"]["segment_share"] == 0.5

    async def test_competitors_share_tiers_rank_dominant_first(self, factory) -> None:
        # Same CPV/region, both active: one holds 80% of the segment volume.
        # The dominant winner must outrank the marginal one even though both
        # match the CPV code and region equally.
        async with factory() as session:
            big = await _make_contractor(session, "Großbau GmbH")
            small = await _make_contractor(session, "Kleinbau GmbH")
            await _award(
                session,
                big,
                value="800000",
                award_date=date.today() - timedelta(days=30),
                region="AT22",
                cpv=["45310000"],
            )
            await _award(
                session,
                big,
                value="100000",
                award_date=date.today() - timedelta(days=60),
                region="AT22",
                cpv=["45310000"],
            )
            await _award(
                session,
                small,
                value="225000",
                award_date=date.today() - timedelta(days=45),
                region="AT22",
                cpv=["45310000"],
            )
            await session.commit()
            await rebuild_all_profiles(factory)

        results = await competitors_for_tender(
            factory, cpv_codes=["45310000"], region="AT22", limit=10
        )
        by_name = {r["name"]: r for r in results}
        assert by_name["Großbau GmbH"]["segment_share"] == 0.8
        assert by_name["Kleinbau GmbH"]["segment_share"] == 0.2
        assert results[0]["name"] == "Großbau GmbH"
        # Großbau: 2 exact + 2 region + 2 active + 1 depth (2 wins)
        # + 4 share (>=30%). Kleinbau: 2 + 2 + 2 + 0 + 3 (>=15%).
        assert by_name["Großbau GmbH"]["relevance_score"] == 11
        assert by_name["Kleinbau GmbH"]["relevance_score"] == 9

    async def test_competitors_excludes_unrelated_sector(self, factory) -> None:
        await self._seed(factory)
        results = await competitors_for_tender(factory, cpv_codes=["99999999"], limit=10)
        assert results == []

    async def test_contractors_in_region_active_only(self, factory) -> None:
        await self._seed(factory)
        results = await contractors_in_region(factory, "AT13", active_only=True)
        # Elektro (active in AT13) only; Sanitär is inactive, Bau Graz is AT22.
        assert len(results) == 1

    async def test_top_contractors_by_value(self, factory) -> None:
        await self._seed(factory)
        results = await top_contractors(factory, limit=10)
        assert results
        assert results[0]["total_award_value"] == 300000.0  # Bau Graz biggest

    async def test_top_contractors_filtered_by_cpv(self, factory) -> None:
        await self._seed(factory)
        results = await top_contractors(factory, cpv_code="45310000", limit=10)
        assert results
        assert results[0]["total_award_value"] == 190000.0  # Elektro sum

    async def test_market_share_sums_to_100(self, factory) -> None:
        await self._seed(factory)
        share = await market_share_estimate(factory, region="AT13", limit=10)
        total = sum(c["share"] for c in share["contractors"])
        assert 0.99 <= total <= 1.01
        assert share["total_value"] == 240000.0  # 100k + 90k + 50k in AT13

    async def test_market_share_by_cpv(self, factory) -> None:
        await self._seed(factory)
        share = await market_share_estimate(factory, cpv_code="45310000", limit=10)
        assert share["total_value"] == 190000.0
        assert share["contractors"][0]["share"] == 1.0  # single contractor
