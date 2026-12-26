"""T07 WARNING acknowledgments: POST /pipelines/{id}/violations/{vid}/acknowledge.

Covers the documented local-only gap in the compliance UI (ComplianceScreen):

    (a) a WARNING ack persists (report GET + the persisted ``pipelines``
        snapshot carry ``acknowledged_by``) and appends a human audit row
    (b) a KO violation cannot be acknowledged (409)
    (c) an unknown violation id is a 404
    (d) the reviewer is the AUTHENTICATED user's email - the endpoint takes
        no identity body value (H2), so a forged body value never lands

The gate here is a fake rulebook emitting one WARNING + one KO so both
severities are exercisable on one pipeline.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select

from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity, Violation
from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT, prompt_driven_model_call

JWT_SECRET = "0123456789abcdef0123456789abcdef_acks"
EMAIL = "reviewer@certus.example.com"
PASSWORD = "Geheim123!"
FORGED = "forged@attacker.example.com"


def warning_and_ko_rulebook(
    plv, *, tender, unpriced_ids=None, preisspiegel=None, quotes=None, market="at"
):
    del market
    return ComplianceReport(
        tender_id=tender.tender_id,
        subject_id=plv.priced_lv_id,
        subject_type="PricedLV",
        validator_version="t07-fake",
        rules_run=["R1"],
        violations=[
            Violation(
                code="FAKE_WARN_KURZTEXT",
                severity=Severity.WARNING,
                domain=RuleDomain.OENORM,
                message="fake gate: Kurztext exceeds the soft limit",
            ),
            Violation(
                code="FAKE_KO_UNPRICED",
                severity=Severity.KO,
                domain=RuleDomain.COMPLETENESS,
                message="fake gate: mandatory position unpriced",
            ),
        ],
    )


@pytest.fixture()
def ack_client(db_session_factory, sync_session_factory, db_isolation, tmp_path):
    """TestClient factory over an app whose gate emits one WARNING + one KO."""

    def _make(*, jwt_secret=None, require_auth=None):
        from fastapi.testclient import TestClient

        from app.api import create_app

        return TestClient(
            create_app(
                model_call=prompt_driven_model_call,
                rulebook_call=warning_and_ko_rulebook,
                ledger_path=tmp_path / "ledger.jsonl",
                session_factory=db_session_factory,
                auth_session_factory=sync_session_factory,
                jwt_secret=jwt_secret,
                require_auth=require_auth,
                default_org_id=db_isolation,
                dataset_root=tmp_path / "datasets",
            )
        )

    return _make


def _register(client, email: str = EMAIL) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": "Reviewer", "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _run_to_gate(client) -> tuple[str, str, str]:
    """Upload + run to the gate; returns (pipeline_id, warning_id, ko_id)."""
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
    by_severity = {v["severity"]: v["violation_id"] for v in report["violations"]}
    return pipe_id, by_severity["WARNING"], by_severity["KO"]


def _audit_rows(db_session_factory, org_id) -> list[dict]:
    from db.models import AuditLog

    with db_session_factory() as session:
        rows = (
            session.execute(select(AuditLog).where(AuditLog.org_id == uuid.UUID(str(org_id))))
            .scalars()
            .all()
        )
        return [{"task_id": r.task_id, "summary": r.summary, "role": r.role.value} for r in rows]


def _user_org_id(db_session_factory, user_id: str) -> str:
    from db.models import User

    with db_session_factory() as session:
        return str(session.get(User, user_id).org_id)


class TestComplianceAcks:
    def test_warning_ack_persists_and_audits(self, ack_client, db_session_factory):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        org_id = _user_org_id(db_session_factory, reg["user"]["id"])
        pipe_id, warning_id, _ko_id = _run_to_gate(client)

        before = client.get(f"/api/v1/pipelines/{pipe_id}/report").json()
        target = next(v for v in before["violations"] if v["violation_id"] == warning_id)
        assert target["acknowledged_by"] is None

        resp = client.post(f"/api/v1/pipelines/{pipe_id}/violations/{warning_id}/acknowledge")
        assert resp.status_code == 200, resp.text
        assert resp.json() == {"id": warning_id, "acknowledged_by": EMAIL}

        after = client.get(f"/api/v1/pipelines/{pipe_id}/report").json()
        acked = next(v for v in after["violations"] if v["violation_id"] == warning_id)
        assert acked["acknowledged_by"] == EMAIL

        review = client.get(f"/api/v1/tenders/{pipe_id}/review").json()
        review_v = next(
            v for v in review["report"]["violations"] if v["violation_id"] == warning_id
        )
        assert review_v["acknowledged_by"] == EMAIL

        # The ack survives a restart round-trip: the persisted snapshot in
        # pipelines.state_data carries acknowledged_by (the UI reload path).
        from db.models import PipelineRun

        with db_session_factory() as session:
            row = session.scalars(
                select(PipelineRun).where(
                    PipelineRun.org_id == uuid.UUID(str(org_id)),
                    PipelineRun.state_data["pipeline_id"].as_string() == pipe_id,
                )
            ).one()
            persisted = row.state_data["report"]["violations"]
        assert (
            next(v for v in persisted if v["violation_id"] == warning_id)["acknowledged_by"]
            == EMAIL
        )

        audits = _audit_rows(db_session_factory, org_id)
        assert any(
            a["task_id"] == "T07"
            and a["role"] == "human"
            and a["summary"] == f"warning acknowledged: {warning_id} by {EMAIL}"
            for a in audits
        )
        assert not any(FORGED in a["summary"] for a in audits)

    def test_ko_ack_is_409(self, ack_client):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        pipe_id, _warning_id, ko_id = _run_to_gate(client)
        resp = client.post(f"/api/v1/pipelines/{pipe_id}/violations/{ko_id}/acknowledge")
        assert resp.status_code == 409
        assert resp.json()["detail"] == "KO-Verstöße können nicht quittiert werden."

    def test_unknown_violation_is_404(self, ack_client):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        pipe_id, _warning_id, _ko_id = _run_to_gate(client)
        resp = client.post(f"/api/v1/pipelines/{pipe_id}/violations/vio_nope/acknowledge")
        assert resp.status_code == 404

    def test_unknown_pipeline_is_404(self, ack_client):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        resp = client.post("/api/v1/pipelines/pipe_nope/violations/vio_x/acknowledge")
        assert resp.status_code == 404

    def test_anonymous_is_401_when_auth_enabled(self, ack_client):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        resp = client.post("/api/v1/pipelines/pipe_nope/violations/vio_x/acknowledge")
        assert resp.status_code == 401

    def test_reviewer_is_authenticated_email_never_body(self, ack_client, db_session_factory):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        org_id = _user_org_id(db_session_factory, reg["user"]["id"])
        pipe_id, warning_id, _ko_id = _run_to_gate(client)

        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/violations/{warning_id}/acknowledge",
            json={"by": FORGED},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["acknowledged_by"] == EMAIL

        report = client.get(f"/api/v1/pipelines/{pipe_id}/report").json()
        acked = next(v for v in report["violations"] if v["violation_id"] == warning_id)
        assert acked["acknowledged_by"] == EMAIL

        audits = _audit_rows(db_session_factory, org_id)
        assert any(EMAIL in a["summary"] and FORGED not in a["summary"] for a in audits)

    def test_ack_requires_run_gate(self, ack_client):
        client = ack_client(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        with open(ONLV, "rb") as fh:
            upload = client.post(
                "/api/v1/tenders/upload",
                files={"file": ("multi_level.onlv", fh, "application/xml")},
            )
        assert upload.status_code == 200
        resp = client.post(
            f"/api/v1/pipelines/{upload.json()['pipeline_id']}/violations/vio_x/acknowledge"
        )
        assert resp.status_code == 409
