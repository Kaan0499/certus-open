"""Phase OSINT: OSINT schema model tests (in-memory SQLite).

Covers the five new tables: entities, entity_aliases, award_records,
contractor_profiles, market_intelligence. Mirrors the conventions of
tests/test_tender_notice_model.py.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

import db.models  # noqa: F401
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import (
    AwardRecord,
    ContractorProfile,
    Entity,
    EntityAlias,
    MarketSnapshot,
)
from db.models.enums import (
    AwardSource,
    EntityType,
    ResolutionMethod,
)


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


async def _entity(session: AsyncSession, **kw) -> Entity:
    defaults = {
        "canonical_name": "Nordbag AG",
        "entity_type": EntityType.CONTRACTOR,
        "country": "AT",
    }
    defaults.update(kw)
    row = Entity(**defaults)
    session.add(row)
    await session.flush()
    return row


class TestEntity:
    async def test_insert_and_query(self, session: AsyncSession) -> None:
        await _entity(session, canonical_name="Dorr AG")
        result = await session.execute(select(Entity))
        rows = result.scalars().all()
        assert len(rows) == 1
        assert rows[0].canonical_name == "Dorr AG"
        assert rows[0].entity_type == EntityType.CONTRACTOR
        assert rows[0].country == "AT"
        assert rows[0].name_variants == []  # default list
        assert rows[0].metadata_ is None  # JSONB column maps to metadata_

    async def test_name_variants_and_metadata_roundtrip(self, session: AsyncSession) -> None:
        row = await _entity(
            session,
            canonical_name="Beispiel Hoch- und Tiefbaugesellschaft m.b.H.",
            name_variants=["Beispiel GmbH", "BEISPIEL"],
            metadata_={"firmenbuch": "FN 12345a", "tags": ["Bau"]},
            registry_id="FN 12345a",
        )
        assert row.name_variants == ["Beispiel GmbH", "BEISPIEL"]
        assert row.metadata_["firmenbuch"] == "FN 12345a"
        assert row.registry_id == "FN 12345a"
        assert row.confidence is None

    async def test_entity_type_validation(self, session: AsyncSession) -> None:
        with pytest.raises(Exception):
            await _entity(session, entity_type="not-a-type")


class TestEntityAlias:
    async def test_unresolved_alias_defaults(self, session: AsyncSession) -> None:
        row = EntityAlias(
            raw_name="Bau GmbH",
            source="TED",
            source_record_id="2026-00123",
        )
        session.add(row)
        await session.flush()
        assert row.entity_id is None
        assert row.resolution_method == ResolutionMethod.UNRESOLVED
        assert row.confidence is None

    async def test_alias_links_to_entity(self, session: AsyncSession) -> None:
        entity = await _entity(session, canonical_name="Bau Gesellschaft mbH")
        alias = EntityAlias(
            raw_name="Bau GmbH",
            entity_id=entity.id,
            source="TED",
            resolution_method=ResolutionMethod.EXACT,
            confidence=1.0,
        )
        session.add(alias)
        await session.flush()
        assert alias.entity_id == entity.id


class TestAwardRecord:
    async def test_insert_and_query(self, session: AsyncSession) -> None:
        winner = await _entity(session, canonical_name="Nordbag AG")
        authority = await _entity(
            session, canonical_name="Stadt Wien", entity_type=EntityType.AUTHORITY
        )
        award = AwardRecord(
            tender_title="Brückensanierung Wien",
            cpv_codes=["45221119"],
            winner_entity_id=winner.id,
            contracting_authority_entity_id=authority.id,
            award_value=Decimal("3800000.00"),
            award_date=date(2025, 6, 1),
            region="AT13",
            source=AwardSource.TED,
            source_url="https://ted.europa.eu/notice/2026-00123",
        )
        session.add(award)
        await session.flush()
        assert award.id is not None
        assert award.currency == "EUR"
        assert award.notice_id is None  # nullable FK

    async def test_dedupe_constraint(self, session: AsyncSession) -> None:
        winner = await _entity(session, canonical_name="Dorr AG")
        kw = {
            "notice_id": "TED-2026-001",  # non-NULL so the UNIQUE fires
            "tender_title": "Straßenbau NÖ",
            "cpv_codes": ["45233120"],
            "winner_entity_id": winner.id,
            "award_value": Decimal("100000.00"),
            "award_date": date(2025, 3, 1),
            "source": AwardSource.TED,
            "source_url": "https://ted.europa.eu/1",
        }
        session.add(AwardRecord(**kw))
        await session.flush()
        session.add(AwardRecord(**kw))
        with pytest.raises(IntegrityError):
            await session.flush()

    async def test_source_enum_validation(self, session: AsyncSession) -> None:
        with pytest.raises(Exception):
            session.add(
                AwardRecord(
                    tender_title="X",
                    award_date=date(2025, 1, 1),
                    source="commercial-aggregator",  # illegal
                    source_url="https://x.at",
                )
            )
            await session.flush()


class TestContractorProfile:
    async def test_upsert_shape(self, session: AsyncSession) -> None:
        entity = await _entity(session, canonical_name="Beispiel GmbH")
        profile = ContractorProfile(
            entity_id=entity.id,
            total_awards=12,
            total_award_value=Decimal("42000000.00"),
            active_regions=["AT13", "AT34"],
            active_cpv_codes=["45210000", "45233120"],
            avg_contract_value=Decimal("3500000.00"),
            median_contract_value=Decimal("2800000.00"),
            first_award_date=date(2019, 2, 1),
            last_award_date=date(2026, 7, 1),
            awards_last_12m=3,
            value_last_12m=Decimal("9000000.00"),
            is_active=True,
            profile_data={"top_authorities": [{"name": "Demofin", "count": 5}]},
        )
        session.add(profile)
        await session.flush()
        assert profile.total_awards == 12
        assert profile.is_active is True
        assert profile.computed_at is not None

    async def test_entity_id_unique(self, session: AsyncSession) -> None:
        entity = await _entity(session, canonical_name="Nordbag AG")
        session.add(ContractorProfile(entity_id=entity.id, total_awards=1))
        await session.flush()
        session.add(ContractorProfile(entity_id=entity.id, total_awards=2))
        with pytest.raises(IntegrityError):
            await session.flush()


class TestMarketSnapshot:
    async def test_insert_and_query(self, session: AsyncSession) -> None:
        snap = MarketSnapshot(
            period_start=date(2025, 8, 1),
            period_end=date(2026, 7, 31),
            region=None,  # all Austria
            cpv_code_prefix=None,  # all construction
            total_notices=1200,
            total_awards=850,
            total_award_value=Decimal("2800000000.00"),
            avg_award_value=Decimal("3294117.65"),
            unique_contractors=210,
            unique_authorities=96,
            top_contractors=[{"name": "Nordbag AG", "value": 240000000.00}],
            top_authorities=[{"name": "Demofin", "notices": 88}],
        )
        session.add(snap)
        await session.flush()
        assert snap.total_awards == 850
        assert snap.top_contractors[0]["name"] == "Nordbag AG"
        assert snap.region is None

    async def test_region_slice(self, session: AsyncSession) -> None:
        snap = MarketSnapshot(
            period_start=date(2026, 1, 1),
            period_end=date(2026, 6, 30),
            region="AT13",
            cpv_code_prefix="452",
            total_awards=10,
        )
        session.add(snap)
        await session.flush()
        assert snap.region == "AT13"
        assert snap.cpv_code_prefix == "452"
