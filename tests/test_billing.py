"""WS-1 billing: the full subscribe -> meter -> invoice -> webhook ->
entitlement chain, proven end to end against a FAKE Stripe transport.

No network, no real keys. The signature scheme tested here is byte-for-byte
the one Stripe documents, so flipping STRIPE_SECRET_KEY/STRIPE_WEBHOOK_SECRET
to TEST-mode values at go-live changes configuration only.
"""

from __future__ import annotations

import json
import time

import pytest


@pytest.fixture()
def price_ids(monkeypatch):
    ids = {"starter": "price_test_starter", "pro": "price_test_pro"}
    monkeypatch.setenv("STRIPE_PRICE_IDS", json.dumps(ids))
    return ids


@pytest.fixture()
def fake_transport():
    from core.billing import FakeStripeTransport

    return FakeStripeTransport()


def _signed(payload: bytes, secret: str) -> str:
    from core.billing import sign_webhook_payload

    return sign_webhook_payload(payload, secret, int(time.time()))


# --------------------------------------------------------------------------
# unit level
# --------------------------------------------------------------------------
class TestSignatureVerification:
    SECRET = "whsec_test_0123456789abcdef"

    def test_valid_signature_passes(self):
        from core.billing import verify_webhook_signature

        payload = b'{"type": "invoice.payment_succeeded"}'
        header = _signed(payload, self.SECRET)
        assert verify_webhook_signature(payload, header, self.SECRET) is True

    def test_tampered_payload_rejected(self):
        from core.billing import verify_webhook_signature

        header = _signed(b'{"a": 1}', self.SECRET)
        assert verify_webhook_signature(b'{"a": 2}', header, self.SECRET) is False

    def test_missing_secret_or_header_rejected(self):
        from core.billing import verify_webhook_signature

        payload = b"{}"
        header = _signed(payload, self.SECRET)
        assert verify_webhook_signature(payload, header, "") is False
        assert verify_webhook_signature(payload, "", self.SECRET) is False

    def test_stale_timestamp_rejected(self):
        from core.billing import sign_webhook_payload, verify_webhook_signature

        stale = sign_webhook_payload(b"{}", self.SECRET, int(time.time()) - 10_000)
        assert verify_webhook_signature(b"{}", stale, self.SECRET) is False

    def test_dunning_ladder_progression(self):
        from core.billing import dunning_ladder

        assert (dunning_ladder(1), dunning_ladder(2), dunning_ladder(3), dunning_ladder(4)) == (
            3,
            7,
            14,
            14,
        )


class TestPlanConfiguration:
    def test_default_hypothesis_plans(self):
        from core.billing import load_plans

        plans = load_plans()
        assert plans["starter"].monthly_amount_cents == 19900
        assert plans["starter"].included_tenders == 10
        assert plans["pro"].monthly_amount_cents == 29900
        assert plans["pro"].currency == "eur"

    def test_price_ids_from_env(self, price_ids):
        from core.billing import load_plans

        plans = load_plans()
        assert plans["starter"].stripe_price_id == "price_test_starter"
        assert plans["pro"].public()["configured_price_id"] is True

    def test_full_json_override(self, monkeypatch):
        monkeypatch.setenv(
            "CERTUS_BILLING_PLANS",
            json.dumps(
                {
                    "enterprise": {
                        "display_name": "Certus Enterprise",
                        "monthly_amount_cents": 99900,
                        "included_tenders": 500,
                    }
                }
            ),
        )
        from core.billing import load_plans

        plans = load_plans()
        assert plans["enterprise"].monthly_amount_cents == 99900
        assert plans["enterprise"].included_tenders == 500


# --------------------------------------------------------------------------
# API level (real app + real Postgres, fake PSP transport)
# --------------------------------------------------------------------------
@pytest.fixture()
def billing_client(make_app, fake_transport, monkeypatch, bootstrap_org):
    """App with billing flag ON and the fake transport wired (dev-mode auth,
    org selected via header - same pattern as the analytics suite)."""
    client = make_app()
    client.app.state.billing_transport_factory = lambda: fake_transport
    client.app.state.stripe_webhook_secret = "whsec_test_secret"

    from core.persistence.config import session_factory as sf
    from db.models import FeatureFlag
    from tests.conftest import CERTUS_TEST_DATABASE_URL

    with sf(CERTUS_TEST_DATABASE_URL)() as s:
        s.add(FeatureFlag(name="billing", org_id=None, enabled=True, note="ws-1 tests"))
        s.commit()

    client.headers.update({"X-Org-Id": bootstrap_org})
    return client


def _sub(client):
    return client.get("/api/v1/billing/subscription").json()


class TestBillingChain:
    def test_flag_off_hides_surface(self, make_app, fake_transport, bootstrap_org):
        client = make_app()
        client.app.state.billing_transport_factory = lambda: fake_transport
        client.headers.update({"X-Org-Id": bootstrap_org})
        r = client.get("/api/v1/billing/subscription")
        assert r.status_code == 404  # surface invisible while dark

    def test_plans_listed_without_billing_state(self, billing_client):
        r = billing_client.get("/api/v1/billing/plans")
        assert r.status_code == 200
        names = {p["name"] for p in r.json()["plans"]}
        assert {"starter", "pro"} <= names

    def test_subscribe_meter_invoice_webhook_entitlement(
        self,
        billing_client,
        fake_transport,
        price_ids,
    ):
        org = billing_client.headers["X-Org-Id"]

        # 0. fresh org -> no subscription yet
        body = _sub(billing_client)
        assert body["plan"] == "none"
        assert body["entitlements"]["service_active"] is False

        # 1. SUBSCRIBE via checkout (fake PSP returns a deterministic URL)
        r = billing_client.post(
            "/api/v1/billing/checkout",
            json={
                "plan": "pro",
                "email": "buyer@baumeister.example.com",
                "success_url": "https://app.certus.example/done",
                "cancel_url": "https://app.certus.example/cancel",
            },
        )
        assert r.status_code == 200, r.text
        checkout = r.json()
        assert checkout["url"].startswith("https://checkout.stripe.test/")
        assert (
            "checkout",
            "buyer@baumeister.example.com",
            "price_test_pro",
            org,
        ) in fake_transport.calls

        # 2. checkout.session.completed webhook binds customer+subscription
        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_1",
                    "customer": "cus_test_42",
                    "subscription": "sub_test_7",
                    "client_reference_id": org,
                }
            },
        }
        payload = json.dumps(event).encode()
        r = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        assert r.status_code == 200 and r.json()["applied"] is True, r.text

        # simulate Stripe telling us the subscription is active on pro
        sub_event = {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_test_7",
                    "customer": "cus_test_42",
                    "status": "active",
                    "current_period_end": 1788000000,
                    "items": {"data": [{"price": {"id": "price_test_pro"}}]},
                }
            },
        }
        payload = json.dumps(sub_event).encode()
        r = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        assert r.json()["applied"] is True
        body = _sub(billing_client)
        assert body["status"] == "active"
        assert body["plan"] == "pro"
        assert "analytics_dashboards" in body["entitlements"]["features"]
        assert body["entitlements"]["service_active"] is True

        # 3. METER: seed two tenders for this org, then report usage
        import uuid as _uuid

        from core.persistence.config import session_factory as _sf
        from db.models import Tender
        from tests.conftest import CERTUS_TEST_DATABASE_URL

        with _sf(CERTUS_TEST_DATABASE_URL)() as s:
            s.execute(
                __import__("sqlalchemy").text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": org},
            )
            for i in range(2):
                s.add(
                    Tender(
                        org_id=_uuid.UUID(org),
                        title=f"LV {i}",
                        source_file_sha=_uuid.uuid4().hex * 2,
                        parsed_data={},
                    )
                )
            s.commit()

        # seed the same counters the public metering endpoint computes
        counters = billing_client.get("/api/v1/usage").json()
        r = billing_client.post(
            "/api/v1/billing/usage/report",
            json={k: v for k, v in counters.items() if k != "org_id"},
        )
        assert r.status_code == 200, r.text
        entries = {e["metric"]: e for e in r.json()["entries"]}
        assert entries["tenders"]["quantity"] == 2
        assert entries["tenders"]["billable_overage"] == 0  # within allowance

        # overage beyond plan allowance becomes billable
        counters["tenders"] += 60  # pro includes 50
        r = billing_client.post(
            "/api/v1/billing/usage/report",
            json={k: v for k, v in counters.items() if k != "org_id"},
        )
        entries = {e["metric"]: e for e in r.json()["entries"]}
        assert entries["tenders"]["billable_overage"] == 12

        # history is auditable
        hist = billing_client.get("/api/v1/billing/usage/history").json()
        assert any(h["metric"] == "tenders" and h["quantity"] == 62 for h in hist["reports"])

        # 4. INVOICE FAILS -> dunning ladder advances
        fail_event = {
            "type": "invoice.payment_failed",
            "data": {
                "object": {
                    "id": "in_test_1",
                    "customer": "cus_test_42",
                    "subscription": "sub_test_7",
                    "client_reference_id": org,
                }
            },
        }
        payload = json.dumps(fail_event).encode()
        r = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        assert r.json()["next_retry_in_days"] == 3
        body = _sub(billing_client)
        assert body["status"] == "past_due"
        assert body["dunning"]["failed_payment_count"] == 1
        assert body["dunning"]["exhausted"] is False

        # more failures exhaust the ladder
        for _ in range(3):
            payload = json.dumps(fail_event).encode()
            billing_client.post(
                "/api/v1/billing/webhook",
                content=payload,
                headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
            )
        body = _sub(billing_client)
        assert body["dunning"]["exhausted"] is True
        assert body["entitlements"]["service_active"] is False

        # 5. payment succeeds again -> service restored, ladder reset
        ok_event = {
            "type": "invoice.payment_succeeded",
            "data": {
                "object": {
                    "id": "in_test_2",
                    "customer": "cus_test_42",
                    "subscription": "sub_test_7",
                    "client_reference_id": org,
                }
            },
        }
        payload = json.dumps(ok_event).encode()
        billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        body = _sub(billing_client)
        assert body["status"] == "active"
        assert body["dunning"]["exhausted"] is False
        assert body["entitlements"]["service_active"] is True

    def test_portal_link_requires_customer(self, billing_client, fake_transport):
        org = billing_client.headers["X-Org-Id"]
        # no stripe customer yet -> 409
        r = billing_client.post("/api/v1/billing/portal-link", json={"return_url": "https://app/x"})
        assert r.status_code == 409

        # bind a customer via checkout completion
        event = {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_9",
                    "customer": "cus_test_99",
                    "client_reference_id": org,
                }
            },
        }
        payload = json.dumps(event).encode()
        wr = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        assert wr.json().get("applied") is True, wr.text
        r = billing_client.post("/api/v1/billing/portal-link", json={"return_url": "https://app/x"})
        assert r.status_code == 200
        assert r.json()["url"] == "https://billing.stripe.test/session/cus_test_99"
        assert ("portal", "cus_test_99", "https://app/x") in fake_transport.calls

    def test_webhook_bad_signature_is_400(self, billing_client):
        payload = json.dumps({"type": "invoice.payment_failed", "data": {"object": {}}}).encode()
        r = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": "t=123,v1=deadbeef"},
        )
        assert r.status_code == 400

    def test_webhook_unknown_event_acknowledged(self, billing_client):
        event = {"type": "payout.created", "data": {"object": {"id": "po_1"}}}
        payload = json.dumps(event).encode()
        r = billing_client.post(
            "/api/v1/billing/webhook",
            content=payload,
            headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
        )
        assert r.status_code == 200
        assert r.json() == {"handled": False, "type": "payout.created"}

    def test_checkout_unknown_plan_422(self, billing_client):
        r = billing_client.post("/api/v1/billing/checkout", json={"plan": "gold"})
        assert r.status_code == 422

    def test_tenant_isolation_of_subscription(self, billing_client, bootstrap_org):
        other_org = "00000000-0000-0000-0000-0000000000aa"
        billing_client.headers.update({"X-Org-Id": other_org})
        body = _sub(billing_client)
        assert body["org_id"] == other_org
        assert body["plan"] == "none"  # sees its own (empty) row only
