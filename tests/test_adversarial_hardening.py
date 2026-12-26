"""Adversarial-hardening regression tests: this week's security fixes, pinned.

Each test replays the attack the fix closed, so none of them can silently
regress:

- GDPR erasure: in JWT mode the endpoint demands a session (401) and the
  token's org must match the target tenant (403) - no cross-org mass
  deletion by an anonymous caller or a foreign tenant (security.py).
- Compliance report: tenant-scoped like every pipeline endpoint (C-2) -
  another org gets a hard 404 (``_get_pipeline`` never leaks existence),
  the owner reaches the endpoint and gets the honest 409 "gate not run".
- Registration: password complexity + sane max length (H2) and no
  self-service joining of an EXISTING org (H-3).
- Pricing confirm: an idempotent double-submit (same record + price) keeps
  ONE feedback row, ONE feedback id and ONE audit row (2-A) - a retried
  request never inflates the human decision trail.
- WARNING acknowledgment: acknowledging the same violation twice is a 409
  ("Bereits quittiert."), never a silent overwrite of the first reviewer.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from db.models import AuditLog
from db.models.vault import VaultFeedback
from spec.contracts.packaging import Trade
from tests.test_compliance_acks import warning_and_ko_rulebook
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT, fake_rulebook_factory

JWT_SECRET = "0123456789abcdef0123456789abcdef_adversarial"
PASSWORD = "Geheim123!"
ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture()
def jwt_client(db_session_factory, sync_session_factory, db_isolation, tmp_path):
    """TestClient factory over a JWT-enabled app (``require_auth`` on).

    ``rulebook`` swaps the T07 gate (the double-ack test mounts the fake
    WARNING+KO rulebook); the default is the recorded ``passed=True`` gate.
    """

    def _make(*, rulebook=None):
        from fastapi.testclient import TestClient

        from app.api import create_app
        from tests.test_t10_orchestrator import prompt_driven_model_call

        return TestClient(
            create_app(
                model_call=prompt_driven_model_call,
                rulebook_call=rulebook or fake_rulebook_factory(True),
                ledger_path=tmp_path / "ledger.jsonl",
                session_factory=db_session_factory,
                auth_session_factory=sync_session_factory,
                jwt_secret=JWT_SECRET,
                require_auth=True,
                default_org_id=db_isolation,
                dataset_root=tmp_path / "datasets",
            )
        )

    return _make


def _register(client, email: str, password: str = PASSWORD, **extra) -> dict:
    body = {"name": "Hardening Probe", "email": email, "password": password, **extra}
    return client.post("/api/v1/auth/register", json=body)


def _run_pipeline_to_report(client) -> tuple[str, str]:
    """Upload + run to the compliance gate; returns (pipeline_id, warning_id)."""
    with open(ONLV, "rb") as fh:
        upload = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )
    assert upload.status_code == 200, upload.text
    pipe_id = upload.json()["pipeline_id"]
    suppliers = [
        {
            "name": "Belgor Bau GmbH",
            "source": "uploaded_list",
            "email": "angebote@belgor-bau.example.com",
            "trades": [t.value for t in Trade],
        }
    ]
    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": suppliers, "replies": []}
    )
    assert r1.status_code == 200, r1.text
    replies = [{"request_id": rid, "text_export": REPLY_TEXT} for rid in r1.json()["request_ids"]]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": suppliers, "replies": replies},
    )
    assert r2.status_code == 200, r2.text
    report = client.get(f"/api/v1/pipelines/{pipe_id}/report").json()
    warning_id = next(v["violation_id"] for v in report["violations"] if v["severity"] == "WARNING")
    return pipe_id, warning_id


# ---------------------------------------------------------------------------
# (a) GDPR deletion: authentication + tenant binding in JWT mode
# ---------------------------------------------------------------------------


def test_gdpr_deletion_requires_admin_in_jwt_mode(jwt_client) -> None:
    """Anonymous caller is a 401; a logged-in user naming ANOTHER org is 403."""
    client = jwt_client()
    foreign_org = str(uuid.uuid4())
    body = {"tenant_id": foreign_org, "confirmed": True}

    anonymous = client.post("/api/v1/tenant/data:deletion", json=body)
    assert anonymous.status_code == 401, anonymous.text
    assert "Nicht angemeldet" in anonymous.json()["detail"]

    reg = _register(client, "gdpr-probe@example.com")
    assert reg.status_code == 201, reg.text
    non_owner = client.post("/api/v1/tenant/data:deletion", json=body)
    assert non_owner.status_code == 403, non_owner.text
    assert "verweigert" in non_owner.json()["detail"]


# ---------------------------------------------------------------------------
# (b) Compliance report: tenant-scoped (C-2)
# ---------------------------------------------------------------------------


def test_compliance_report_is_tenant_scoped(make_app) -> None:
    """Cross-org report reads are a 404; the owner gets the 409 gate-not-run."""
    client = make_app()
    with open(ONLV, "rb") as fh:
        xml = fh.read().decode("utf-8") + f"\n<!-- adversarial-{uuid.uuid4().hex} -->\n"
    upload = client.post(
        "/api/v1/tenders/upload",
        headers={"X-Tenant-Id": ORG_A},
        json={"xml": xml},
    )
    assert upload.status_code == 200, upload.text
    pipe_id = upload.json()["pipeline_id"]

    foreign = client.get(f"/api/v1/pipelines/{pipe_id}/report", headers={"X-Tenant-Id": ORG_B})
    assert foreign.status_code == 404, foreign.text
    assert str(pipe_id) in foreign.json()["detail"]

    owner = client.get(f"/api/v1/pipelines/{pipe_id}/report", headers={"X-Tenant-Id": ORG_A})
    assert owner.status_code == 409, owner.text
    assert owner.json()["detail"] == "compliance gate has not run yet"


# ---------------------------------------------------------------------------
# (c) Registration: password policy (H2)
# ---------------------------------------------------------------------------


def test_register_rejects_weak_passwords(make_app) -> None:
    """No uppercase / >128 chars are 422s; a compliant password is a 201."""
    client = make_app()
    weak = [
        "password123",  # no uppercase
        "passwort123",  # all lowercase
        "Aa1" + "x" * 197,  # valid pattern, but 200 chars > the 128 cap
    ]
    for candidate in weak:
        resp = _register(client, f"pw-{uuid.uuid4().hex[:8]}@example.com", candidate)
        assert resp.status_code == 422, (candidate, resp.text)

    ok = _register(client, f"pw-ok-{uuid.uuid4().hex[:8]}@example.com", "Passwort123")
    assert ok.status_code == 201, ok.text


# ---------------------------------------------------------------------------
# (d) Registration: no self-service org join (H-3)
# ---------------------------------------------------------------------------


def test_register_rejects_org_join(make_app, monkeypatch) -> None:
    """org_id in the register body is a 403 unless provisioning re-enables it."""
    monkeypatch.delenv("CERTUS_ALLOW_ORG_JOIN", raising=False)
    client = make_app()
    resp = _register(client, "joiner@example.com", org_id=str(uuid.uuid4()))
    assert resp.status_code == 403, resp.text
    assert "Selbstregistrierung" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# (e) Pricing confirm: idempotent double-submit (2-A)
# ---------------------------------------------------------------------------


def test_confirm_is_idempotent(make_app, db_session) -> None:
    """Same record + price twice: same feedback_id, ONE audit row, ONE feedback row."""
    client = make_app()
    ingest = client.post(
        "/api/v1/vault/ingest",
        headers={"X-Tenant-Id": ORG_A},
        json={
            "positions": [
                {
                    "position_text": "Bauschutt BM-1 abfahren",
                    "gaeb_code": "01.01.001",
                    "unit": "t",
                    "price_raw": "80",
                    "date": "2025-03-10",
                    "supplier": "Abbruch AG",
                    "project": None,
                }
            ]
        },
    )
    assert ingest.status_code == 200, ingest.text
    listing = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_A})
    assert listing.status_code == 200, listing.text
    record_id = listing.json()["records"][0]["id"]

    body = {"record_id": record_id, "price": "85"}
    headers = {"X-Tenant-Id": ORG_A}
    first = client.post("/api/v1/pricing/confirm", headers=headers, json=body)
    assert first.status_code == 200, first.text
    second = client.post("/api/v1/pricing/confirm", headers=headers, json=body)
    assert second.status_code == 200, second.text
    assert second.json()["feedback_id"] == first.json()["feedback_id"]

    audits = [
        row for row in db_session.scalars(select(AuditLog)).all() if row.task_id == "pricing-engine"
    ]
    assert len(audits) == 1, [row.summary for row in audits]

    accepted = db_session.scalars(
        select(VaultFeedback).where(
            VaultFeedback.vault_record_id == uuid.UUID(record_id),
            VaultFeedback.action == "accepted",
        )
    ).all()
    assert len(accepted) == 1


# ---------------------------------------------------------------------------
# (f) WARNING ack: double acknowledgment is a 409
# ---------------------------------------------------------------------------


def test_double_ack_is_409(jwt_client) -> None:
    """First ack 200; acknowledging the SAME violation again is a 409."""
    client = jwt_client(rulebook=warning_and_ko_rulebook)
    reg = _register(client, "ack-probe@example.com")
    assert reg.status_code == 201, reg.text
    pipe_id, warning_id = _run_pipeline_to_report(client)

    first = client.post(f"/api/v1/pipelines/{pipe_id}/violations/{warning_id}/acknowledge")
    assert first.status_code == 200, first.text
    assert first.json()["acknowledged_by"] == "ack-probe@example.com"

    second = client.post(f"/api/v1/pipelines/{pipe_id}/violations/{warning_id}/acknowledge")
    assert second.status_code == 409, second.text
    assert "Bereits quittiert" in second.json()["detail"]
