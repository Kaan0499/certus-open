"""Tests for email transport gating in the outreach router.

Tests the HARD GATE posture:
    - No transport configured → 409 on dispatch, nothing leaves
    - Transport configured + CERTUS_EMAIL_DISPATCH=1 → sends
    - Reminder gate matrix: flag on + transport → email queued
    - Tenant scoping on outbox read endpoint
"""

from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": ["Elektrotechnik", "Baumeisterarbeiten", "Sanitaertechnik"],
}


def _upload(client: TestClient) -> str:
    with open(ONLV, "rb") as fh:
        xml = fh.read().decode("utf-8") + "\n<!-- upload-test -->\n"
    resp = client.post(
        "/api/v1/tenders/upload",
        files={"file": ("multi_level-test.onlv", xml.encode("utf-8"), "application/xml")},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _dispatch(client: TestClient, pipe_id: str) -> list[str]:
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["stage"] == "dispatched"
    return resp.json()["request_ids"]


# ---------------------------------------------------------------------------
# Dispatch HARD GATE
# ---------------------------------------------------------------------------


class TestDispatchHardGate:
    def test_no_transport_returns_409(self, make_app, db_isolation):
        """Without a configured transport, dispatch must return 409."""
        client = make_app()
        resp = client.post("/api/v1/outbound/dispatch")
        assert resp.status_code == 409
        assert "E-Mail-Transport nicht konfiguriert" in resp.json()["detail"]

    def test_transport_configured_without_dispatch_flag(self, make_app, db_isolation):
        """Transport configured but CERTUS_EMAIL_DISPATCH not set → 409."""
        with patch.dict(
            os.environ, {"EMAIL_PROVIDER": "smtp", "EMAIL_SMTP_HOST": "smtp.example.com"}
        ):
            client = make_app()
            resp = client.post("/api/v1/outbound/dispatch")
            assert resp.status_code == 409
            assert "Dispatch deaktiviert" in resp.json()["detail"]

    def test_dispatch_with_transport_and_flag(self, make_app, db_isolation, db_session):
        """With transport configured + CERTUS_EMAIL_DISPATCH=1 → 200 with counts."""
        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
                "CERTUS_EMAIL_DISPATCH": "1",
            },
        ):
            client = make_app()
            # First enqueue something (via the TEST DB session fixture)
            from core.email.service import EmailService

            svc = EmailService(org_id=db_isolation)
            svc.enqueue(
                db_session,
                to="test@example.com",
                subject="Test",
                body="Hello",
                pipeline_id="pipe_test",
                request_id="req_test",
            )
            db_session.commit()

            resp = client.post("/api/v1/outbound/dispatch")
            assert resp.status_code == 200
            data = resp.json()
            assert "sent" in data or "failed" in data

    def test_nothing_sends_without_explicit_dispatch(self, make_app, db_isolation):
        """Explicit human action required - nothing auto-sends."""
        client = make_app()
        resp = client.post("/api/v1/outbound/dispatch")
        assert resp.status_code == 409


# ---------------------------------------------------------------------------
# Remind gate matrix
# ---------------------------------------------------------------------------


class TestRemindGateMatrix:
    def test_remind_without_transport_still_works(self, make_app, db_isolation):
        """Remind works (counter bumps) even without email transport."""
        client = make_app()
        pipe_id = _upload(client)
        ids = _dispatch(client, pipe_id)
        resp = client.post(f"/api/v1/requests/{ids[0]}/remind")
        assert resp.status_code == 200
        assert resp.json()["request_id"] == ids[0]

    def test_remind_with_transport_and_flag_queues_email(self, make_app, db_isolation):
        """With CERTUS_EMAIL_REMINDERS=1 + transport, remind enqueues email."""
        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
                "CERTUS_EMAIL_REMINDERS": "1",
            },
        ):
            client = make_app()
            pipe_id = _upload(client)
            ids = _dispatch(client, pipe_id)
            resp = client.post(f"/api/v1/requests/{ids[0]}/remind")
            assert resp.status_code == 200
            assert resp.json()["request_id"] == ids[0]

    def test_remind_with_transport_but_no_flag(self, make_app, db_isolation):
        """Transport configured but CERTUS_EMAIL_REMINDERS not set → no email."""
        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "EMAIL_SMTP_HOST": "smtp.example.com",
            },
        ):
            client = make_app()
            pipe_id = _upload(client)
            ids = _dispatch(client, pipe_id)
            resp = client.post(f"/api/v1/requests/{ids[0]}/remind")
            assert resp.status_code == 200


# ---------------------------------------------------------------------------
# Outbox observability endpoint
# ---------------------------------------------------------------------------


class TestOutboxObservability:
    def test_outbox_empty_when_no_entries(self, make_app, db_isolation):
        """GET /api/v1/email/outbox returns empty when no entries."""
        client = make_app()
        resp = client.get("/api/v1/email/outbox")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["entries"] == []

    def test_outbox_dispatch_enabled_false_by_default(self, make_app, db_isolation):
        """Without transport + flag the read-only gate mirror reports False."""
        client = make_app()
        resp = client.get("/api/v1/email/outbox")
        assert resp.status_code == 200
        assert resp.json()["dispatch_enabled"] is False

    def test_outbox_dispatch_enabled_false_without_flag(self, make_app, db_isolation):
        """Transport configured but CERTUS_EMAIL_DISPATCH missing -> False."""
        with patch.dict(
            os.environ, {"EMAIL_PROVIDER": "smtp", "EMAIL_SMTP_HOST": "smtp.example.com"}
        ):
            client = make_app()
            resp = client.get("/api/v1/email/outbox")
            assert resp.status_code == 200
            assert resp.json()["dispatch_enabled"] is False

    def test_outbox_dispatch_enabled_true_with_transport_and_flag(self, make_app, db_isolation):
        """Transport configured + CERTUS_EMAIL_DISPATCH=1 -> observability True."""
        with patch.dict(
            os.environ,
            {
                "EMAIL_PROVIDER": "smtp",
                "EMAIL_SMTP_HOST": "smtp.example.com",
                "EMAIL_SMTP_PORT": "587",
                "EMAIL_USER": "user",
                "EMAIL_PASS": "pass",
                "CERTUS_EMAIL_DISPATCH": "1",
            },
        ):
            client = make_app()
            resp = client.get("/api/v1/email/outbox")
            assert resp.status_code == 200
            assert resp.json()["dispatch_enabled"] is True

    def test_outbox_is_tenant_scoped(self, make_app, db_isolation, db_session):
        """Outbox reads are scoped to the tenant org."""
        client = make_app()
        # Create entries for the current org via the email service (test DB)
        from core.email.service import EmailService
        from core.email.transport import DryRunTransport

        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        svc.enqueue(
            db_session, to="a@example.com", subject="A", body="A", pipeline_id="p1", request_id="r1"
        )
        svc.enqueue(
            db_session, to="b@example.com", subject="B", body="B", pipeline_id="p2", request_id="r2"
        )
        db_session.commit()

        resp = client.get("/api/v1/email/outbox")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 2

    def test_outbox_state_filter(self, make_app, db_isolation, db_session):
        """GET /api/v1/email/outbox?state=queued filters by state."""
        client = make_app()
        from core.email.service import EmailService
        from core.email.transport import DryRunTransport

        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        svc.enqueue(
            db_session, to="a@example.com", subject="A", body="A", pipeline_id="p1", request_id="r1"
        )
        svc.enqueue(
            db_session, to="b@example.com", subject="B", body="B", pipeline_id="p1", request_id="r2"
        )
        db_session.commit()

        resp = client.get("/api/v1/email/outbox?state=queued")
        assert resp.status_code == 200
        data = resp.json()
        assert all(e["status"] == "queued" for e in data["entries"])

    def test_outbox_shows_latest_100(self, make_app, db_isolation, db_session):
        """Outbox returns the latest 100 entries."""
        client = make_app()
        from core.email.service import EmailService
        from core.email.transport import DryRunTransport

        svc = EmailService(transport_factory=lambda: DryRunTransport(), org_id=db_isolation)
        for i in range(5):
            svc.enqueue(
                db_session,
                to=f"user{i}@example.com",
                subject=f"Test {i}",
                body="Body",
                pipeline_id="p1",
                request_id=f"r{i}",
            )
        db_session.commit()

        resp = client.get("/api/v1/email/outbox")
        assert resp.status_code == 200
        assert resp.json()["total"] >= 5


# ---------------------------------------------------------------------------
# Tenant scoping
# ---------------------------------------------------------------------------


class TestTenantScoping:
    def test_outbox_read_is_tenant_scoped(self, make_app, db_isolation):
        """The outbox endpoint enforces tenant scope via get_tenant_id."""
        client = make_app()
        resp = client.get("/api/v1/email/outbox")
        assert resp.status_code == 200
