"""Phase OSINT: intelligence API endpoint tests.

Mounts the standalone intelligence router (like test_api_auth mounts the auth
router) on a memory-SQLite DB so no repo state is touched. Covers all 7
endpoints: status codes, response shapes, auth (401), pagination, and filter
params.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker

import db.models  # noqa: F401
from app.api.auth_store import AuthStore
from app.api.routes_auth import create_auth_router
from app.api.routes_intelligence import create_intelligence_router
from core.osint.market_intel import AUSTRIAN_STATES
from core.osint.profile_builder import rebuild_all_profiles
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import AwardRecord, Entity
from db.models.enums import AwardSource, EntityType

EMAIL = "hans.mueller@certus.example.com"
NAME = "Hans Müller"
PASSWORD = "Geheim123!"


async def _seed(engine) -> None:
    """Create schema + seed entities/awards/profiles in the memory DB."""
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = session_factory(engine)
    async with factory() as session:
        elektro = Entity(
            canonical_name="Elektro Wien GmbH",
            name_variants=["Elektro Wien GmbH"],
            entity_type=EntityType.CONTRACTOR,
        )
        bau = Entity(
            canonical_name="Bau Graz GmbH",
            name_variants=["Bau Graz GmbH"],
            entity_type=EntityType.CONTRACTOR,
        )
        stadt = Entity(
            canonical_name="Stadt Wien",
            name_variants=["Stadt Wien"],
            entity_type=EntityType.AUTHORITY,
        )
        session.add_all([elektro, bau, stadt])
        await session.flush()
        for value, region, days, cpv in [
            ("100000", "AT13", 20, ["45310000"]),
            ("90000", "AT13", 40, ["45310000"]),
            ("300000", "AT22", 60, ["45210000"]),
        ]:
            session.add(
                AwardRecord(
                    notice_id=f"aw-{uuid.uuid4()}",
                    tender_title="Testvorhaben",
                    cpv_codes=cpv,
                    contracting_authority_entity_id=stadt.id,
                    winner_entity_id=elektro.id if region == "AT13" else bau.id,
                    award_value=Decimal(value),
                    currency="EUR",
                    award_date=date.today() - timedelta(days=days),
                    region=region,
                    source=AwardSource.TED,
                    source_url="https://ted.europa.eu/test",
                    raw_data={},
                )
            )
        await session.commit()
    await rebuild_all_profiles(factory)


@pytest.fixture
def client(tmp_path) -> TestClient:
    from sqlalchemy import create_engine as sa_create_engine

    from db.base import Base

    engine = create_memory_engine()
    asyncio.run(_seed(engine))
    factory = session_factory(engine)
    # DB-backed auth on an isolated file database (tmp-scoped)
    sync_engine = sa_create_engine(
        f"sqlite:///{(tmp_path / 'auth.db')}", connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(sync_engine)
    auth_store = AuthStore(sessionmaker(bind=sync_engine, expire_on_commit=False))

    app = FastAPI(title="intelligence-test")
    app.include_router(create_auth_router(store=auth_store))
    app.include_router(create_intelligence_router(auth_store, factory))
    return TestClient(app)


def _register(client: TestClient) -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": NAME, "email": EMAIL, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text


class TestAuthRequired:
    def test_all_endpoints_401_without_token(self, client) -> None:
        paths = [
            "/api/v1/intelligence/contractors",
            "/api/v1/intelligence/contractors/00000000-0000-0000-0000-000000000000",
            "/api/v1/intelligence/competitors?cpv_codes=45210000",
            "/api/v1/intelligence/market/overview",
            "/api/v1/intelligence/market/regional",
            "/api/v1/intelligence/market/trends",
            "/api/v1/intelligence/awards",
        ]
        for path in paths:
            resp = client.get(path)
            assert resp.status_code == 401, f"{path} -> {resp.status_code}"


class TestContractors:
    def test_list_contractors(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors")
        assert resp.status_code == 200
        body = resp.json()
        assert isinstance(body, list)
        assert len(body) == 2  # Elektro + Bau Graz
        # Ordered by total value desc: Bau Graz (300k) first.
        assert body[0]["total_award_value"] == 300000.0

    def test_filter_by_region(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors?region=AT13")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 1
        assert body[0]["name"] == "Elektro Wien GmbH"

    def test_filter_active_only(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors?active_only=true")
        assert resp.status_code == 200
        assert all(r["is_active"] for r in resp.json())

    def test_pagination(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors?limit=1&offset=1")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 1
        assert body[0]["name"] == "Elektro Wien GmbH"  # second by value

    def test_contractor_detail(self, client) -> None:
        _register(client)
        listing = client.get("/api/v1/intelligence/contractors").json()
        entity_id = listing[0]["entity_id"]
        resp = client.get(f"/api/v1/intelligence/contractors/{entity_id}")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_awards"] == 1
        assert body["awards_last_12m"] == 1
        assert body["profile_data"] is not None
        assert "quarterly_award_counts" in body["profile_data"]
        assert body["computed_at"]

    def test_contractor_404(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors/00000000-0000-0000-0000-000000000000")
        assert resp.status_code == 404

    def test_contractor_400_invalid_uuid(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/contractors/not-a-uuid")
        assert resp.status_code == 400


class TestCompetitors:
    def test_competitors_returns_relevant(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/competitors?cpv_codes=45310000&region=AT13")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 1
        assert body[0]["name"] == "Elektro Wien GmbH"
        assert body[0]["relevance_score"] >= 2

    def test_competitors_requires_cpv(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/competitors")
        assert resp.status_code == 422  # missing required query param

    def test_competitors_empty_cpv_400(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/competitors?cpv_codes=")
        assert resp.status_code == 400


class TestMarket:
    def test_overview(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/market/overview")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_awards"] == 3
        assert body["total_award_value"] == 490000.0
        assert body["unique_contractors"] == 2
        assert "top_contractors" in body
        assert "top_authorities" in body
        # top lists resolve entity names (never raw UUIDs on the UI)
        assert body["top_contractors"]
        assert all(t.get("name") for t in body["top_contractors"])
        assert body["top_authorities"]
        assert all(t.get("name") for t in body["top_authorities"])

    def test_regional_9_states(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/market/regional")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 9
        regions = {r["region"] for r in body}
        assert regions == set(AUSTRIAN_STATES.values())
        # regional snapshots also resolve top-list names
        with_names = [t.get("name") for s in body for t in s["top_contractors"]]
        assert any(with_names)

    def test_trends(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/market/trends?months=6")
        assert resp.status_code == 200
        body = resp.json()
        assert "trending_sectors" in body
        assert "seasonality" in body
        assert "as_of" in body


class TestAwards:
    def test_list_awards(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/awards")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 3
        assert body[0]["winner_name"]  # names resolved
        assert body[0]["authority_name"] == "Stadt Wien"
        # Sorted newest first.
        dates = [a["award_date"] for a in body]
        assert dates == sorted(dates, reverse=True)

    def test_filter_by_winner_name(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/awards?winner_name=elektro")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 2
        assert all(a["winner_name"] == "Elektro Wien GmbH" for a in body)

    def test_filter_by_winner_name_no_match_returns_empty(self, client) -> None:
        # A name matching no entity must return [] (empty id set means
        # "no results", never "no filter").
        _register(client)
        resp = client.get("/api/v1/intelligence/awards?winner_name=zzz-exists-nicht")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_filter_by_cpv(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/awards?cpv_code=45310000")
        assert resp.status_code == 200
        assert len(resp.json()) == 2

    def test_filter_by_region_and_date(self, client) -> None:
        _register(client)
        today = date.today().isoformat()
        resp = client.get("/api/v1/intelligence/awards?region=AT22&date_to=" + today)
        assert resp.status_code == 200
        body = resp.json()
        assert len(body) == 1
        assert body[0]["winner_name"] == "Bau Graz GmbH"

    def test_pagination(self, client) -> None:
        _register(client)
        resp = client.get("/api/v1/intelligence/awards?limit=2&offset=1")
        assert resp.status_code == 200
        assert len(resp.json()) == 2
