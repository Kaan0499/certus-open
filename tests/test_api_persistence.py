"""Phase 2 API persistence tests.

Verify the org-scoped endpoints persist data and enforce tenant isolation:
org A cannot read org B's tenders/pipelines/audit-log (403). Uses an
in-memory SQLite session factory wired into create_app.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncEngine

import db.models  # noqa: F401
from app.api.main import create_app
from db.base import Base
from db.engine import create_memory_engine, session_factory


@pytest.fixture(autouse=True)
def _allow_org_join_provisioning(monkeypatch):
    """Fixtures PROVISION users into fresh orgs (trusted path) - the public
    route default denies self-service org joining (adversarial H-3)."""
    monkeypatch.setenv("CERTUS_ALLOW_ORG_JOIN", "1")


ROOT = Path(__file__).resolve().parents[1]
ONLV_FIXTURE = ROOT / "tests/fixtures/onlv/multi_level.onlv"


@pytest.fixture
def engine() -> AsyncEngine:
    import asyncio

    engine = create_memory_engine()
    asyncio.run(_create_all(engine))
    return engine


async def _create_all(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def _make_client(engine: AsyncEngine, tmp: Path) -> TestClient:
    from sqlalchemy import create_engine as sa_create_engine
    from sqlalchemy.orm import sessionmaker as sync_sessionmaker

    from db.base import Base

    sync_engine = sa_create_engine(
        f"sqlite:///{tmp / 'auth.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(sync_engine)  # auth tables on the isolated file db
    app = create_app(
        persistence_session_factory=session_factory(engine),
        auth_session_factory=sync_sessionmaker(bind=sync_engine, expire_on_commit=False),
        dataset_root=tmp / "datasets",
    )
    return TestClient(app)


def _register_org_and_user(client: TestClient, name: str) -> str:
    """Create an org via API, register a user bound to it, return org_id."""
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
            "password": "Passwort123",
            "org_id": org_id,
        },
    )
    assert reg.status_code == 201, reg.text
    return org_id


@pytest.fixture
def ctx(tmp_path: Path):
    import asyncio

    engine = create_memory_engine()
    asyncio.run(_create_all(engine))
    client = _make_client(engine, tmp_path)
    return {"engine": engine, "client": client}


def test_upload_tender_persists_and_lists(ctx) -> None:
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgP")

    with open(ONLV_FIXTURE, "rb") as handle:
        upload = client.post(
            f"/api/v1/orgs/{org_id}/tenders",
            files={"file": ("multi_level.onlv", handle, "application/xml")},
        )
    assert upload.status_code == 201, upload.text
    body = upload.json()
    assert body["pipeline_id"]
    assert body["stage"] == "ingested"
    assert body["position_count"] > 0

    listed = client.get(f"/api/v1/orgs/{org_id}/pipelines")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1
    assert listed.json()[0]["stage"] == "ingested"

    detail = client.get(f"/api/v1/orgs/{org_id}/pipelines/{body['pipeline_id']}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["state_data"]["tender"]["title"] == body["title"]


def test_org_isolation_403(ctx) -> None:
    """Org A's data is invisible to org B (403 on cross-org access)."""
    client = ctx["client"]
    org_a = _register_org_and_user(client, "OrgA")
    org_b = _register_org_and_user(client, "OrgB")

    # Act as A again (registering B swapped the session cookie to B's user).
    login_a = client.post(
        "/api/v1/auth/login",
        json={"email": "orga@example.com", "password": "Passwort123"},
    )
    assert login_a.status_code == 200, login_a.text

    # Upload to A as A's user.
    with open(ONLV_FIXTURE, "rb") as handle:
        upload = client.post(
            f"/api/v1/orgs/{org_a}/tenders",
            files={"file": ("multi_level.onlv", handle, "application/xml")},
        )
    assert upload.status_code == 201, upload.text

    # Now act as B - B cannot list A's org.
    login = client.post(
        "/api/v1/auth/login",
        json={"email": "orgb@example.com", "password": "Passwort123"},
    )
    assert login.status_code == 200, login.text

    assert client.get(f"/api/v1/orgs/{org_a}/pipelines").status_code == 403
    assert client.get(f"/api/v1/orgs/{org_a}/audit-log").status_code == 403
    # And B cannot see its own empty org's pipelines as anything but 200 [].
    assert client.get(f"/api/v1/orgs/{org_b}/pipelines").status_code == 200


def test_audit_log_queryable(ctx) -> None:
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgL")

    with open(ONLV_FIXTURE, "rb") as handle:
        upload = client.post(
            f"/api/v1/orgs/{org_id}/tenders",
            files={"file": ("multi_level.onlv", handle, "application/xml")},
        )
    assert upload.status_code == 201, upload.text

    log = client.get(f"/api/v1/orgs/{org_id}/audit-log")
    assert log.status_code == 200, log.text
    # Pipeline stage transitions are persisted to audit_log on uploads.
    entries = log.json()
    assert isinstance(entries, list)
    assert len(entries) >= 1, "upload must append an audit_log entry"
    assert entries[0]["task_id"] == "T01"
    assert entries[0]["event"] == "progress"
    assert "ingested" in entries[0]["summary"]


def test_unauthenticated_is_401(ctx) -> None:
    client = ctx["client"]
    assert client.get("/api/v1/orgs/nope/pipelines").status_code == 401
