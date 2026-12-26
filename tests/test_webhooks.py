"""M2: outbound webhooks - signed, retried, best-effort event delivery.

Drives the real DB-backed app (``make_app``) exactly like test_api_keys:
the registry surface is admin-only, secrets are shown once at creation and
never listed, org isolation is a hard 404. Delivery is proven by
monkeypatching ``core.webhooks._post`` (the ONLY network touchpoint of
core/webhooks.py) with a recording fake - HMAC signatures are recomputed
over the EXACT captured body, retries and demo-gating are asserted end to
end through the pipeline routes (upload -> run -> gate -> export).
"""

from __future__ import annotations

import hashlib
import hmac as _hmac
import json
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from db.models import AuditLog, Organization, User, Webhook
from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

JWT_SECRET = "unit-test-secret-m2-webhooks-integration!"  # >= 32 chars
PASSWORD = "Geheim123!"
ADMIN_EMAIL = "admin@certus.example.com"

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


class _FakeTransport:
    """Records every ``core.webhooks._post`` call; fails the first N tries."""

    def __init__(self, *, status: int = 200, fail_times: int = 0):
        self.requests: list[dict[str, Any]] = []
        self.status = status
        self.fail_times = fail_times

    def __call__(self, url: str, *, headers: dict, content: str, timeout: float) -> int:
        self.requests.append(
            {"url": url, "headers": dict(headers), "body": content, "timeout": timeout}
        )
        if len(self.requests) <= self.fail_times:
            raise RuntimeError("Verbindung verweigert (fake transport)")
        return self.status


def _patch_transport(monkeypatch: Any, **kwargs: Any) -> _FakeTransport:
    """Bind the fake transport + zero backoff (tests stay fast)."""
    fake = _FakeTransport(**kwargs)
    monkeypatch.setattr("core.webhooks._post", fake)
    monkeypatch.setattr("core.webhooks._BACKOFF_SECONDS", (0.0, 0.0))
    return fake


def _register(client: TestClient, email: str = ADMIN_EMAIL, name: str = "Hans Admin") -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text


def _login(client: TestClient, email: str, password: str = PASSWORD) -> None:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text


def _create_webhook(
    client: TestClient,
    *,
    name: str = "Kunden-System",
    url: str = "https://kunde.example.at/hooks/certus",
    events: list[str] | None = None,
    enabled: bool | None = None,
) -> dict:
    body: dict[str, Any] = {"name": name, "url": url}
    if events is not None:
        body["events"] = events
    if enabled is not None:
        body["enabled"] = enabled
    resp = client.post("/api/v1/webhooks", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _admin_org_id(db_session_factory: Any, email: str = ADMIN_EMAIL) -> str:
    from sqlalchemy import select

    with db_session_factory() as session:
        admin = session.scalar(select(User).where(User.email == email))
        assert admin is not None
        return str(admin.org_id)


def _webhook_row(db_session_factory: Any, name: str = "Kunden-System") -> Webhook:
    from sqlalchemy import select

    with db_session_factory() as session:
        row = session.scalar(select(Webhook).where(Webhook.name == name))
        assert row is not None
        session.expunge(row)
        return row


def _upload(client: TestClient) -> str:
    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload", files={"file": ("lv.onlv", fh, "application/xml")}
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _dispatch(client: TestClient, pipe_id: str) -> dict:
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": [SUPPLIER], "replies": []}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _replies_and_gate(client: TestClient, pipe_id: str, *, gate: bool = True) -> dict:
    rids = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["request_ids"]
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in rids],
            "gate": gate,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _event_types(fake: _FakeTransport) -> list[str]:
    return [json.loads(r["body"])["type"] for r in fake.requests]


def _seed_foreign_org_admin(db_session_factory: Any) -> str:
    """A second org with its own admin (owner bypasses RLS by design)."""
    from app.api.auth_store import hash_password
    from db.models.enums import UserRole

    with db_session_factory() as session:
        org = Organization(name="Org B", slug=f"org-b-{uuid.uuid4().hex[:8]}")
        session.add(org)
        session.flush()
        session.add(
            User(
                id=f"usr_{uuid.uuid4().hex}",
                org_id=org.id,
                email="boss@org-b.example.com",
                full_name="Boss B",
                role=UserRole.ADMIN,
                password_hash=hash_password(PASSWORD),
                auth_version=0,
                is_active=True,
            )
        )
        session.commit()
        return str(org.id)


# ---------------------------------------------------------------------------
# registry CRUD
# ---------------------------------------------------------------------------


class TestRegistryLifecycle:
    def test_create_returns_secret_exactly_once(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        created = _create_webhook(client)

        assert len(created["secret"]) >= 32
        view = created["webhook"]
        assert view["name"] == "Kunden-System"
        assert view["url"] == "https://kunde.example.at/hooks/certus"
        assert view["events"] == []
        assert view["enabled"] is True
        assert view["delivery_count"] == 0
        assert view["last_status"] is None
        # the secret never appears in the webhook metadata itself
        assert "secret" not in view
        assert created["secret"] not in str(view)

    def test_listing_never_carries_the_secret(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        created = _create_webhook(client)

        listed = client.get("/api/v1/webhooks")
        assert listed.status_code == 200, listed.text
        hooks = listed.json()["webhooks"]
        assert len(hooks) == 1
        assert hooks[0]["id"] == created["webhook"]["id"]
        assert "secret" not in hooks[0]
        assert created["secret"] not in listed.text

    def test_update_changes_metadata_never_secret(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        created = _create_webhook(client)
        wid = created["webhook"]["id"]

        resp = client.put(
            f"/api/v1/webhooks/{wid}",
            json={
                "name": "Neuer Name",
                "url": "https://neu.example.at/hook",
                "events": ["tender.ingested"],
                "enabled": False,
            },
        )
        assert resp.status_code == 200, resp.text
        view = resp.json()
        assert view["name"] == "Neuer Name"
        assert view["url"] == "https://neu.example.at/hook"
        assert view["events"] == ["tender.ingested"]
        assert view["enabled"] is False
        assert "secret" not in view
        assert created["secret"] not in resp.text

    def test_delete_then_gone(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        wid = _create_webhook(client)["webhook"]["id"]

        assert client.delete(f"/api/v1/webhooks/{wid}").status_code == 204
        assert client.get("/api/v1/webhooks").json()["webhooks"] == []
        assert client.delete(f"/api/v1/webhooks/{wid}").status_code == 404

    def test_invalid_url_is_422_german(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        for bad in ("ftp://kunde.at/hook", "not-a-url", "https://"):
            resp = client.post("/api/v1/webhooks", json={"name": "X", "url": bad})
            assert resp.status_code == 422, bad
            assert "http" in resp.json()["detail"].lower()

    def test_unknown_event_type_is_422_german(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        resp = client.post(
            "/api/v1/webhooks",
            json={"name": "X", "url": "https://kunde.at/hook", "events": ["nope.event"]},
        )
        assert resp.status_code == 422
        assert "Ereignistyp" in resp.json()["detail"]

    def test_empty_name_is_422_german(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        resp = client.post("/api/v1/webhooks", json={"name": "  ", "url": "https://kunde.at/hook"})
        assert resp.status_code == 422
        assert "Name" in resp.json()["detail"]

    def test_disabled_webhook_never_delivered(self, make_app, monkeypatch):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client, enabled=False)
        fake = _patch_transport(monkeypatch)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        assert resp.status_code == 200, resp.text
        assert fake.requests == []

    def test_event_filter_only_matches_subscribed_types(self, make_app, monkeypatch):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client, events=["tender.ingested"])
        fake = _patch_transport(monkeypatch)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        assert resp.status_code == 200, resp.text
        pipe_id = resp.json()["pipeline_id"]
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": [SUPPLIER], "replies": []}
        )
        assert resp.status_code == 200, resp.text
        # only the subscribed event was delivered
        assert _event_types(fake) == ["tender.ingested"]


# ---------------------------------------------------------------------------
# tenant isolation (RLS / org scoping)
# ---------------------------------------------------------------------------


class TestTenantIsolation:
    def test_foreign_admin_cannot_see_or_touch_webhook(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        wid = _create_webhook(client)["webhook"]["id"]
        _seed_foreign_org_admin(db_session_factory)

        foreign = make_app(jwt_secret=JWT_SECRET)
        _login(foreign, "boss@org-b.example.com")
        # org B sees an empty list, never org A's webhooks
        assert foreign.get("/api/v1/webhooks").json()["webhooks"] == []
        # cross-org touch attempts are a hard 404 (no existence leak)
        assert foreign.delete(f"/api/v1/webhooks/{wid}").status_code == 404
        assert foreign.put(f"/api/v1/webhooks/{wid}", json={"enabled": False}).status_code == 404
        assert foreign.post(f"/api/v1/webhooks/{wid}/test").status_code == 404


# ---------------------------------------------------------------------------
# signing (HMAC) + envelope
# ---------------------------------------------------------------------------


class TestHmacDelivery:
    def test_test_ping_signature_headers_and_envelope(
        self, make_app, monkeypatch, db_session_factory
    ):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        created = _create_webhook(client)
        secret = created["secret"]
        org_id = _admin_org_id(db_session_factory)
        fake = _patch_transport(monkeypatch)

        resp = client.post(f"/api/v1/webhooks/{created['webhook']['id']}/test")
        assert resp.status_code == 200, resp.text
        assert resp.json()["ok"] is True

        assert len(fake.requests) == 1
        req = fake.requests[0]
        headers = {k.lower(): v for k, v in req["headers"].items()}
        body = json.loads(req["body"])
        # recomputable HMAC over the EXACT wire body with the one-time secret
        expected = (
            "sha256="
            + _hmac.new(
                secret.encode("utf-8"), req["body"].encode("utf-8"), hashlib.sha256
            ).hexdigest()
        )
        assert headers["x-certus-signature"] == expected
        assert headers["x-certus-event"] == "test.ping"
        assert headers["x-certus-event-id"] == body["event_id"]
        assert headers["x-certus-timestamp"].isdigit()
        assert headers["content-type"] == "application/json"
        # envelope contract
        assert body["type"] == "test.ping"
        assert body["org_id"] == org_id
        assert body["pipeline_id"] is None
        assert "occurred_at" in body
        assert body["data"] == {"message": "Certus Webhook-Test"}


# ---------------------------------------------------------------------------
# delivery retry + never-break-the-pipeline
# ---------------------------------------------------------------------------


class TestDeliveryRetry:
    def test_failing_endpoint_retried_three_times_route_still_ok(
        self, make_app, monkeypatch, db_session_factory
    ):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client)
        fake = _patch_transport(monkeypatch, fail_times=99)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        # emit never breaks the route despite every attempt failing
        assert resp.status_code == 200, resp.text
        assert len(fake.requests) == 3

        row = _webhook_row(db_session_factory)
        assert row.delivery_count == 3
        assert row.last_status == "error"
        assert row.last_error is not None and "Verbindung verweigert" in row.last_error
        assert row.last_delivered_at is None

    def test_eventual_success_after_retries_records_ok(
        self, make_app, monkeypatch, db_session_factory
    ):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client)
        fake = _patch_transport(monkeypatch, fail_times=2)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        assert resp.status_code == 200, resp.text
        assert len(fake.requests) == 3

        row = _webhook_row(db_session_factory)
        assert row.delivery_count == 3
        assert row.last_status == "ok"
        assert row.last_error is None
        assert row.last_delivered_at is not None


# ---------------------------------------------------------------------------
# event emission over the real pipeline flow
# ---------------------------------------------------------------------------


class TestEventEmission:
    def test_full_lifecycle_emits_all_events(self, make_app, monkeypatch):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client)  # events=[] -> ALL events
        fake = _patch_transport(monkeypatch)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        pipe_id = resp.json()["pipeline_id"]

        dispatch = client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": [SUPPLIER], "replies": []}
        )
        assert dispatch.status_code == 200, dispatch.text
        assert _event_types(fake) == ["tender.ingested", "pipeline.dispatched"]
        dispatch_body = json.loads(fake.requests[-1]["body"])
        assert dispatch_body["data"]["request_count"] > 0

        rids = dispatch.json()["request_ids"]
        gate = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={
                "suppliers": [SUPPLIER],
                "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in rids],
            },
        )
        assert gate.status_code == 200, gate.text
        assert gate.json()["stage"] == "compliance_checked"
        assert _event_types(fake) == [
            "tender.ingested",
            "pipeline.dispatched",
            "pipeline.replies_ingested",
            "pipeline.reconciled",
            "pipeline.gate_passed",
        ]

        approved = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve", json={"reviewer": "hans@certus.example.com"}
        )
        assert approved.status_code == 200, approved.text
        # human confirmation has no event type - still exactly 5 deliveries
        assert len(fake.requests) == 5

        exported = client.post(f"/api/v1/pipelines/{pipe_id}/export")
        assert exported.status_code == 200, exported.text
        assert "<ONLV" in exported.text
        assert _event_types(fake)[-1] == "pipeline.exported"

        # header always matches the envelope type; envelope ids are unique
        event_ids = [json.loads(r["body"])["event_id"] for r in fake.requests]
        for req, etype in zip(fake.requests, _event_types(fake), strict=True):
            assert req["headers"]["X-Certus-Event"] == etype
        assert len(set(event_ids)) == len(event_ids)

    def test_gate_halted_emits_gate_halted(self, make_app, monkeypatch):
        client = make_app(passed=False, jwt_secret=JWT_SECRET)
        _register(client)
        _create_webhook(client)
        fake = _patch_transport(monkeypatch)

        with open(ONLV, "rb") as fh:
            resp = client.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        pipe_id = resp.json()["pipeline_id"]
        _dispatch(client, pipe_id)
        gate = _replies_and_gate(client, pipe_id)
        assert gate["halted"] is True
        assert _event_types(fake)[-1] == "pipeline.gate_halted"
        assert "pipeline.gate_passed" not in _event_types(fake)


# ---------------------------------------------------------------------------
# demo mode: zero external sends
# ---------------------------------------------------------------------------


class TestDemoMode:
    def test_demo_mode_never_delivers(
        self, db_session_factory, sync_session_factory, db_isolation, tmp_path, monkeypatch
    ):
        from app.api import create_app

        app = TestClient(
            create_app(
                model_call=None,
                ledger_path=tmp_path / "demo_ledger.jsonl",
                session_factory=db_session_factory,
                auth_session_factory=sync_session_factory,
                jwt_secret="x" * 40,
                require_auth=True,
                default_org_id=db_isolation,
                dataset_root=tmp_path / "datasets",
                demo_mode=True,
            )
        )
        _register(app, email="wh-demo@example.example.com")
        created = _create_webhook(app)
        fake = _patch_transport(monkeypatch)

        with open(ONLV, "rb") as fh:
            resp = app.post(
                "/api/v1/tenders/upload", files={"file": ("x.onlv", fh, "application/xml")}
            )
        assert resp.status_code == 200, resp.text
        # zero external POSTs in demo mode - the whole emit path short-circuits
        assert fake.requests == []

        # the manual probe is demo-gated too (502, no external send)
        probe = app.post(f"/api/v1/webhooks/{created['webhook']['id']}/test")
        assert probe.status_code == 502
        assert "Demo" in probe.json()["detail"]
        assert fake.requests == []
        app.close()


# ---------------------------------------------------------------------------
# audit trail
# ---------------------------------------------------------------------------


class TestAudit:
    def test_webhook_mutations_are_audited(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client)
        created = _create_webhook(client)
        wid = created["webhook"]["id"]
        assert client.put(f"/api/v1/webhooks/{wid}", json={"enabled": False}).status_code == 200
        assert client.delete(f"/api/v1/webhooks/{wid}").status_code == 204

        org_id = uuid.UUID(_admin_org_id(db_session_factory))
        with db_session_factory() as session:
            rows = session.scalars(
                select(AuditLog)
                .where(AuditLog.org_id == org_id)
                .order_by(AuditLog.created_at.asc())
            ).all()
        summaries = " | ".join(r.summary for r in rows)
        assert "webhook 'Kunden-System' created" in summaries
        assert "webhook 'Kunden-System' updated" in summaries
        assert "webhook 'Kunden-System' deleted" in summaries
        # the signing secret never lands in the audit stream
        assert created["secret"] not in summaries
