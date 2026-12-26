"""Phase 3 consent-gate tests.

Verify the consent gate actually blocks usage: an artifact with
consent_status=pending (or revoked) cannot be labeled, split, or otherwise
prepared for eval use. Uses in-memory SQLite + tmp dataset_root.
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
from tests.conftest import sync_auth_session_factory as _sync_auth_factory

ROOT = Path(__file__).resolve().parents[1]
ONLV_FIXTURE = ROOT / "tests/fixtures/onlv/multi_level.onlv"


async def _create_all(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@pytest.fixture
def ctx(tmp_path: Path):
    engine = create_memory_engine()
    asyncio.run(_create_all(engine))
    app = create_app(
        persistence_session_factory=session_factory(engine),
        auth_session_factory=_sync_auth_factory(tmp_path),
        dataset_root=tmp_path / "datasets",
    )
    return {"client": TestClient(app), "engine": engine}


@pytest.fixture(autouse=True)
def _allow_org_join_provisioning(monkeypatch):
    """Dataset fixtures PROVISION users into fresh orgs (trusted path) -
    the public route default denies self-service org joining (H-3)."""
    monkeypatch.setenv("CERTUS_ALLOW_ORG_JOIN", "1")


def _org(client: TestClient, name: str) -> str:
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


def _upload(client: TestClient, org_id: str) -> str:
    with open(ONLV_FIXTURE, "rb") as handle:
        resp = client.post(
            f"/api/v1/orgs/{org_id}/datasets/upload",
            files={"file": ("doc.onlv", handle, "application/xml")},
            data={"artifact_type": "onlv", "source_document_id": "doc.onlv"},
        )
    assert resp.status_code == 201, resp.text
    return resp.json()["artifact"]["id"]


def test_pending_artifact_cannot_be_labeled_or_split(ctx) -> None:
    client = ctx["client"]
    org_id = _org(client, "OrgGate")
    art_id = _upload(client, org_id)

    # The consent gate blocks both downstream uses while pending.
    label = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/label",
        json={"label_json": {"expected_total": "1"}},
    )
    assert label.status_code == 403, label.text
    assert "consent" in label.json()["detail"].lower()

    split = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/split",
        data={"split": "eval"},
    )
    assert split.status_code == 403, split.text


def test_grant_requires_scope(ctx) -> None:
    client = ctx["client"]
    org_id = _org(client, "OrgScope")
    art_id = _upload(client, org_id)

    resp = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/consent",
        json={"status": "granted", "scope": ""},
    )
    assert resp.status_code == 422, resp.text


def test_revoked_consent_reblocks_usage(ctx) -> None:
    client = ctx["client"]
    org_id = _org(client, "OrgRevoke")
    art_id = _upload(client, org_id)

    client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/consent",
        json={"status": "granted", "scope": "use for model evaluation"},
    ).raise_for_status()
    labeled = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/label",
        json={"label_json": {"expected_total": "2"}},
    )
    assert labeled.status_code == 200, labeled.text

    revoked = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/consent",
        json={"status": "revoked"},
    )
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["consent_status"] == "revoked"

    # After revocation the gate re-engages: labeling is refused again.
    re_label = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/label",
        json={"label_json": {"expected_total": "3"}},
    )
    assert re_label.status_code == 403, re_label.text


def test_unknown_artifact_type_422_and_bad_uuid_422(ctx) -> None:
    client = ctx["client"]
    org_id = _org(client, "OrgBad")
    with open(ONLV_FIXTURE, "rb") as handle:
        resp = client.post(
            f"/api/v1/orgs/{org_id}/datasets/upload",
            files={"file": ("doc.onlv", handle, "application/xml")},
            data={"artifact_type": "bogus", "source_document_id": "doc.onlv"},
        )
    assert resp.status_code == 422, resp.text

    bad_uuid = client.post(
        f"/api/v1/orgs/{org_id}/datasets/not-a-uuid/label",
        json={"label_json": {"x": 1}},
    )
    assert bad_uuid.status_code == 422
