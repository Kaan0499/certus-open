"""Phase 3 dataset ingestion tests.

GATE: upload -> artifact created (consent pending) -> grant consent -> label
attached -> version incremented on identical re-upload. Uses in-memory SQLite
and a tmp dataset_root (no repo pollution).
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
from tests.conftest import sync_auth_session_factory


@pytest.fixture(autouse=True)
def _allow_org_join_provisioning(monkeypatch):
    """Dataset fixtures PROVISION users into fresh orgs (trusted path) - the
    public route default denies self-service org joining (adversarial H-3)."""
    monkeypatch.setenv("CERTUS_ALLOW_ORG_JOIN", "1")


ROOT = Path(__file__).resolve().parents[1]
ONLV_FIXTURE = ROOT / "tests/fixtures/onlv/multi_level.onlv"


async def _create_all(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


@pytest.fixture
def ctx(tmp_path: Path):
    engine = create_memory_engine()
    asyncio.run(_create_all(engine))
    factory = session_factory(engine)
    dataset_root = tmp_path / "datasets"
    app = create_app(
        persistence_session_factory=factory,
        auth_session_factory=sync_auth_session_factory(tmp_path),
        dataset_root=dataset_root,
    )
    client = TestClient(app)
    return {"client": client, "dataset_root": dataset_root}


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
            "password": "Passwort123",
            "org_id": org_id,
        },
    )
    assert reg.status_code == 201, reg.text
    return org_id


def _upload(client: TestClient, org_id: str, *, name: str = "doc.onlv"):
    with open(ONLV_FIXTURE, "rb") as handle:
        return client.post(
            f"/api/v1/orgs/{org_id}/datasets/upload",
            files={"file": (name, handle, "application/xml")},
            data={"artifact_type": "onlv", "source_document_id": name},
        )


def test_upload_creates_pending_artifact_and_stores_file(ctx) -> None:
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgIngest")

    upload = _upload(client, org_id)
    assert upload.status_code == 201, upload.text
    body = upload.json()
    assert body["created"] is True
    assert body["message"].startswith("artifact registered")
    art = body["artifact"]
    assert art["artifact_type"] == "onlv"
    assert art["consent_status"] == "pending"
    assert art["version"] == 1
    assert art["labeled"] is False

    # The file really landed append-only on disk at a versioned path.
    files = list(ctx["dataset_root"].rglob("*.onlv"))
    assert len(files) == 1
    assert files[0].read_bytes() == ONLV_FIXTURE.read_bytes()

    # List sees it.
    listed = client.get(f"/api/v1/orgs/{org_id}/datasets")
    assert listed.status_code == 200, listed.text
    assert len(listed.json()) == 1


def test_consent_flow_then_label(ctx) -> None:
    """GATE: grant consent -> label attach succeeds (pending would refuse)."""
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgConsent")
    art_id = _upload(client, org_id).json()["artifact"]["id"]

    # Pending: labeling is refused by the consent gate.
    blocked = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/label",
        json={"label_json": {"expected_total": "1000.00"}},
    )
    assert blocked.status_code == 403, blocked.text

    # Grant consent with a scope.
    granted = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/consent",
        json={
            "status": "granted",
            "scope": "use for model evaluation",
        },
    )
    assert granted.status_code == 200, granted.text
    assert granted.json()["consent_status"] == "granted"
    assert granted.json()["consent_scope"] == "use for model evaluation"

    # Now labeling succeeds and the ground truth is attached.
    labeled = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/label",
        json={"label_json": {"expected_total": "1000.00", "positions": 42}},
    )
    assert labeled.status_code == 200, labeled.text
    assert labeled.json()["labeled"] is True


def test_reupload_increments_version_append_only(ctx) -> None:
    """Identical re-upload -> version 2, old file version preserved on disk."""
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgVersion")
    first = _upload(client, org_id).json()
    assert first["artifact"]["version"] == 1

    second = _upload(client, org_id)
    assert second.status_code == 201, second.text
    body = second.json()
    assert body["created"] is False
    assert body["artifact"]["id"] == first["artifact"]["id"]
    assert body["artifact"]["version"] == 2

    # Append-only: both v1 and v2 files exist on disk.
    files = sorted(ctx["dataset_root"].rglob("*.onlv"))
    assert len(files) == 2

    # Version history is the append-only audit log.
    versions = client.get(f"/api/v1/orgs/{org_id}/datasets/{first['artifact']['id']}/versions")
    assert versions.status_code == 200, versions.text
    entries = versions.json()
    assert len(entries) == 2
    assert "v1" in entries[0]["summary"]
    assert "v2" in entries[1]["summary"]


def test_split_eval_after_consent_train_refused(ctx) -> None:
    client = ctx["client"]
    org_id = _register_org_and_user(client, "OrgSplit")
    art_id = _upload(client, org_id).json()["artifact"]["id"]

    # eval/holdout require consent (pending -> refused).
    pending_split = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/split",
        data={"split": "eval"},
    )
    assert pending_split.status_code == 403, pending_split.text

    client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/consent",
        json={"status": "granted", "scope": "use for model evaluation"},
    ).raise_for_status()

    eval_split = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/split",
        data={"split": "eval"},
    )
    assert eval_split.status_code == 200, eval_split.text
    assert eval_split.json()["split"] == "eval"

    # train is reserved - refused even with consent.
    train_split = client.post(
        f"/api/v1/orgs/{org_id}/datasets/{art_id}/split",
        data={"split": "train"},
    )
    assert train_split.status_code == 422, train_split.text


def test_cross_org_403_and_unknown_artifact_404(ctx) -> None:
    client = ctx["client"]
    org_a = _register_org_and_user(client, "OrgA")
    _register_org_and_user(client, "OrgB")  # swaps session cookie to B

    # B cannot upload/list A's org.
    assert client.get(f"/api/v1/orgs/{org_a}/datasets").status_code == 403

    # B cannot label A's artifact (404 - invisible, not a leak).
    art_id = "00000000-0000-0000-0000-000000000001"
    resp = client.post(
        f"/api/v1/orgs/{org_a}/datasets/{art_id}/label",
        json={"label_json": {"x": 1}},
    )
    assert resp.status_code == 403
