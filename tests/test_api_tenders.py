"""Tender discovery API tests.

Covers list pagination/filters, detail, saved search CRUD,
and alerts matching (sqlite ctx). The "Meine Angebote" surface
(GET /api/v1/tenders/mine) is a get_tenant_id/DB-backed endpoint, so its
tests run on the canonical Postgres ``make_app`` fixture (RLS GUC + real
tenant scoping), exactly like the outreach/multitenant suites.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

import db.models  # noqa: F401
from app.api.main import create_app
from db.base import Base
from db.engine import create_memory_engine, session_factory
from tests.test_t10_orchestrator import ONLV

PASSWORD = "Passwort123"

#: The fixture ONLV's <Bezeichnung> - replaced per upload to mint distinct
#: source_file_sha values (one upload per org per content).
_FIXTURE_TITLE = b"Neubau Buerogebaeude Linz"


async def _create_all(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@pytest.fixture(autouse=True)
def _allow_org_join_provisioning(monkeypatch):
    monkeypatch.setenv("CERTUS_ALLOW_ORG_JOIN", "1")


@pytest.fixture
def ctx(tmp_path: Path):
    engine = create_memory_engine()
    asyncio.run(_create_all(engine))
    from sqlalchemy import create_engine as sa_create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker

    sync_engine = sa_create_engine(
        f"sqlite:///{tmp_path / 'auth.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(sync_engine)
    client = TestClient(
        create_app(
            persistence_session_factory=session_factory(engine),
            auth_session_factory=sync_sessionmaker(bind=sync_engine, expire_on_commit=False),
            dataset_root=tmp_path / "datasets",
        ),
    )
    return {"engine": engine, "client": client}


def _register_org_and_user(client: TestClient, name: str) -> str:
    resp = client.post(
        "/api/v1/orgs",
        json={"name": name, "slug": name.lower().replace(" ", "-")},
    )
    assert resp.status_code == 201, resp.text
    org_id = resp.json()["id"]
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "name": name,
            "email": f"{name.lower()}@example.com",
            "password": PASSWORD,
            "org_id": org_id,
        },
    )
    assert reg.status_code == 201, reg.text
    return org_id


def _login(client: TestClient, name: str) -> None:
    resp = client.post(
        "/api/v1/auth/login", json={"email": f"{name.lower()}@example.com", "password": PASSWORD}
    )
    assert resp.status_code == 200, resp.text


class TestList:
    def test_list_returns_tenders(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders")
        assert resp.status_code == 200
        body = resp.json()
        assert "items" in body and "total" in body and "page" in body and "page_size" in body

    def test_pagination(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?page=1&page_size=2")
        assert resp.status_code == 200
        body = resp.json()
        assert len(body["items"]) <= 2
        assert body["total"] >= 0

    def test_filter_by_q(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?q=Stra%C3%9Fenbau")
        assert resp.status_code == 200
        assert isinstance(resp.json()["items"], list)

    def test_filter_by_source(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?source=ted")
        assert resp.status_code == 200
        assert isinstance(resp.json()["items"], list)

    def test_filter_by_cpv(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?cpv=45210000")
        assert resp.status_code == 200
        assert isinstance(resp.json()["items"], list)

    def test_filter_by_deadline_after(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?deadline_after=2026-01-01")
        assert resp.status_code == 200
        assert isinstance(resp.json()["items"], list)

    def test_sort(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?sort=-estimated_value")
        assert resp.status_code == 200
        assert isinstance(resp.json()["items"], list)

    def test_page_size_max(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders?page_size=100")
        assert resp.status_code == 200
        assert len(resp.json()["items"]) <= 100


class TestDetail:
    def test_detail_returns_tender(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        listing = client.get("/api/v1/tenders").json()
        if listing["items"]:
            tender_id = listing["items"][0]["id"]
            resp = client.get(f"/api/v1/tenders/{tender_id}")
            assert resp.status_code == 200
            body = resp.json()
            assert "description" in body
            assert "cpv_codes_full" in body

    def test_detail_404(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders/00000000-0000-0000-0000-000000000000")
        assert resp.status_code == 404

    def test_detail_invalid_id(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders/not-a-uuid")
        assert resp.status_code == 400


class TestSavedSearch:
    def test_create_saved_search(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.post(
            "/api/v1/tenders/searches", json={"name": "Meine Suche", "filters": {"q": "Straße"}}
        )
        assert resp.status_code == 201
        body = resp.json()
        assert body["name"] == "Meine Suche"
        assert body["filters"]["q"] == "Straße"

    def test_list_saved_searches(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        client.post("/api/v1/tenders/searches", json={"name": "Suche 1", "filters": {}})
        resp = client.get("/api/v1/tenders/searches")
        assert resp.status_code == 200
        assert isinstance(resp.json(), list)

    def test_delete_saved_search(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.post("/api/v1/tenders/searches", json={"name": "Zum Löschen", "filters": {}})
        assert resp.status_code == 201
        search_id = resp.json()["id"]
        resp = client.delete(f"/api/v1/tenders/searches/{search_id}")
        assert resp.status_code == 204
        resp = client.get("/api/v1/tenders/searches")
        assert not any(s["id"] == search_id for s in resp.json())

    def test_delete_not_found(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.delete("/api/v1/tenders/searches/00000000-0000-0000-0000-000000000000")
        assert resp.status_code == 404


class TestAlerts:
    def test_alerts_empty_when_no_saved_searches(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        resp = client.get("/api/v1/tenders/alerts")
        assert resp.status_code == 200
        assert resp.json()["alerts"] == []

    def test_alerts_return_matched(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        client.post(
            "/api/v1/tenders/searches", json={"name": "Nahe Frist", "filters": {"source": "TED"}}
        )
        resp = client.get("/api/v1/tenders/alerts")
        assert resp.status_code == 200
        body = resp.json()
        assert "alerts" in body
        for alert in body["alerts"]:
            assert "search_id" in alert and "matched_count" in alert and "notices" in alert

    def test_alerts_with_days_param(self, ctx) -> None:
        client = ctx["client"]
        _register_org_and_user(client, "MyOrg")
        _login(client, "MyOrg")
        client.post("/api/v1/tenders/searches", json={"name": "Test", "filters": {}})
        resp = client.get("/api/v1/tenders/alerts?days=7")
        assert resp.status_code == 200
        assert "alerts" in resp.json()

    def test_401_without_auth(self, ctx) -> None:
        client = ctx["client"]
        resp = client.get("/api/v1/tenders")
        assert resp.status_code == 401
        resp = client.get("/api/v1/tenders/alerts")
        assert resp.status_code == 401


# --------------------------------------------------------------------------
# "Meine Angebote" - GET /api/v1/tenders/mine (the caller's uploaded tenders)
# --------------------------------------------------------------------------


def _onlv_variant(i: int) -> bytes:
    """The fixture ONLV with a distinct title (distinct content sha)."""
    return ONLV.read_bytes().replace(_FIXTURE_TITLE, f"Variante {i} Bauvorhaben".encode())


def _upload_onlv(client: TestClient, *, content: bytes | None = None, headers=None) -> dict:
    data = content if content is not None else ONLV.read_bytes()
    resp = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("multi_level.onlv", data, "application/xml")},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _seed_org(db_session, name: str):
    """Insert an org row directly (make_app has no persistence router)."""
    from db.models import Organization

    org = Organization(name=name, slug=name.lower())
    db_session.add(org)
    db_session.commit()
    return org


class TestMine:
    def test_list_shape_after_upload(self, make_app) -> None:
        client = make_app()
        upload = _upload_onlv(client)
        resp = client.get("/api/v1/tenders/mine")
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert set(body) == {"items", "total", "limit", "offset"}
        assert body["total"] == 1
        assert len(body["items"]) == 1
        item = body["items"][0]
        assert set(item) == {
            "tender_id",
            "pipeline_id",
            "title",
            "auftraggeber",
            "stage",
            "position_count",
            "trade_package_count",
            "price_status",
            "onlv_version",
            "source_document_id",
            "created_at",
            "last_activity_at",
        }
        # The UI's tender handle is the pipeline id, exactly like the upload
        # contract (TenderUploadResult.tender_id == pipeline_id).
        assert item["pipeline_id"] == upload["pipeline_id"]
        assert item["stage"] == "ingested"
        assert item["title"] == upload["title"]
        assert item["auftraggeber"] == upload["auftraggeber"]
        assert item["position_count"] == upload["position_count"] == 6
        assert item["price_status"] == upload["price_status"]
        assert item["created_at"]
        assert item["last_activity_at"]

    def test_tenant_isolated(self, make_app, db_session, monkeypatch) -> None:
        monkeypatch.setenv("CERTUS_ALLOW_HEADER_TENANT", "1")
        client = make_app()
        org_a = _seed_org(db_session, "OrgA")
        org_b = _seed_org(db_session, "OrgB")
        upload_a = _upload_onlv(client, headers={"X-Tenant-Id": str(org_a.id)})
        upload_b = _upload_onlv(client, headers={"X-Tenant-Id": str(org_b.id)})
        assert upload_a["pipeline_id"] != upload_b["pipeline_id"]
        body_a = client.get("/api/v1/tenders/mine", headers={"X-Tenant-Id": str(org_a.id)}).json()
        assert body_a["total"] == 1
        assert body_a["items"][0]["pipeline_id"] == upload_a["pipeline_id"]
        body_b = client.get("/api/v1/tenders/mine", headers={"X-Tenant-Id": str(org_b.id)}).json()
        assert body_b["total"] == 1
        assert body_b["items"][0]["pipeline_id"] == upload_b["pipeline_id"]

    def test_pagination_and_newest_first_ordering(self, make_app) -> None:
        client = make_app()
        for i in range(1, 4):
            _upload_onlv(client, content=_onlv_variant(i))
        full = client.get("/api/v1/tenders/mine").json()
        assert full["total"] == 3
        # newest upload first (created_at desc)
        assert [item["title"] for item in full["items"]] == [
            "Variante 3 Bauvorhaben",
            "Variante 2 Bauvorhaben",
            "Variante 1 Bauvorhaben",
        ]
        page = client.get("/api/v1/tenders/mine?limit=2&offset=0").json()
        assert page["limit"] == 2
        assert page["offset"] == 0
        assert len(page["items"]) == 2
        page2 = client.get("/api/v1/tenders/mine?limit=2&offset=2").json()
        assert len(page2["items"]) == 1
        assert page2["items"][0]["title"] == "Variante 1 Bauvorhaben"

    def test_limit_bounds(self, make_app) -> None:
        client = make_app()
        assert client.get("/api/v1/tenders/mine?limit=0").status_code == 422
        assert client.get("/api/v1/tenders/mine?limit=101").status_code == 422

    def test_401_without_session_when_auth_enabled(self, make_app, db_session) -> None:
        org = _seed_org(db_session, "MeineOrg")
        client = make_app(jwt_secret="x" * 32, require_auth=True)
        assert client.get("/api/v1/tenders/mine").status_code == 401
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "name": "Owner",
                "email": "owner@example.com",
                "password": PASSWORD,
                "org_id": str(org.id),
            },
        )
        assert resp.status_code == 201, resp.text
        _login(client, "owner")
        assert client.get("/api/v1/tenders/mine").status_code == 200

    def test_empty_list_before_any_upload(self, make_app) -> None:
        client = make_app()
        body = client.get("/api/v1/tenders/mine").json()
        assert body == {"items": [], "total": 0, "limit": 20, "offset": 0}
