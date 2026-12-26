"""Phase B3: billing entitlement enforcement on tender creation.

The gate (``enforce_tender_quota`` on POST /tenders/upload and /tenders/import)
must be a strict no-op while the ``billing`` flag is off (the suite-wide
default) and enforce the plan limit once it is on:

- flag ON + under limit            -> creation succeeds, usage counter moves;
- flag ON + at limit, no overage   -> structured 402 tender_limit_reached;
- flag ON + at limit, with overage -> allowed + tagged (X-Billing-Overage);
- flag OFF                          -> creation unaffected (regression proof);
- payment_failed webhook           -> service inactive -> 402 on creation.

Usage counting mirrors GET /api/v1/usage exactly (plain org tender count), so
the assertions below read the same counters the metering push bills.
"""

from __future__ import annotations

import json
import time
import uuid

import pytest
from sqlalchemy import text


@pytest.fixture()
def fake_transport():
    from core.billing import FakeStripeTransport

    return FakeStripeTransport()


@pytest.fixture()
def price_ids(monkeypatch):
    ids = {"starter": "price_test_starter", "pro": "price_test_pro"}
    monkeypatch.setenv("STRIPE_PRICE_IDS", json.dumps(ids))
    return ids


def _signed(payload: bytes, secret: str) -> str:
    from core.billing import sign_webhook_payload

    return sign_webhook_payload(payload, secret, int(time.time()))


@pytest.fixture()
def entitled_client(make_app, fake_transport, monkeypatch, price_ids, bootstrap_org):
    """App with the billing flag ON, fake PSP transport and webhook secret."""
    client = make_app()
    client.app.state.billing_transport_factory = lambda: fake_transport
    client.app.state.stripe_webhook_secret = "whsec_test_secret"

    from core.persistence.config import session_factory as sf
    from db.models import FeatureFlag
    from tests.conftest import CERTUS_TEST_DATABASE_URL

    with sf(CERTUS_TEST_DATABASE_URL)() as s:
        s.add(FeatureFlag(name="billing", org_id=None, enabled=True, note="b3 tests"))
        s.commit()

    client.headers.update({"X-Org-Id": bootstrap_org})
    return client


def _webhook(client, event: dict) -> dict:
    payload = json.dumps(event).encode()
    r = client.post(
        "/api/v1/billing/webhook",
        content=payload,
        headers={"stripe-signature": _signed(payload, "whsec_test_secret")},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _subscribe_active(client, org: str, *, plan: str = "starter") -> None:
    """checkout -> customer binds -> subscription active on ``plan``."""
    price_id = f"price_test_{plan}"
    r = client.post(
        "/api/v1/billing/checkout",
        json={
            "plan": plan,
            "email": "buyer@baumeister.example.com",
            "success_url": "https://app.certus.example/done",
            "cancel_url": "https://app.certus.example/cancel",
        },
    )
    assert r.status_code == 200, r.text
    summary = _webhook(
        client,
        {
            "type": "checkout.session.completed",
            "data": {
                "object": {
                    "id": "cs_test_1",
                    "customer": "cus_test_42",
                    "subscription": "sub_test_7",
                    "client_reference_id": org,
                }
            },
        },
    )
    assert summary["applied"] is True
    summary = _webhook(
        client,
        {
            "type": "customer.subscription.updated",
            "data": {
                "object": {
                    "id": "sub_test_7",
                    "customer": "cus_test_42",
                    "status": "active",
                    "current_period_end": 1788000000,
                    "items": {"data": [{"price": {"id": price_id}}]},
                }
            },
        },
    )
    assert summary["applied"] is True


def _seed_tenders(org: str, n: int) -> None:
    """Seed ``n`` tenders for the org (same shape the metering endpoint counts)."""
    from core.persistence.config import session_factory as sf
    from db.models import Tender
    from tests.conftest import CERTUS_TEST_DATABASE_URL

    with sf(CERTUS_TEST_DATABASE_URL)() as s:
        s.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"),
            {"t": org},
        )
        for i in range(n):
            s.add(
                Tender(
                    org_id=uuid.UUID(org),
                    title=f"LV {i}",
                    source_file_sha=uuid.uuid4().hex * 2,
                    parsed_data={},
                )
            )
        s.commit()


def _usage_tenders(client) -> int:
    return int(client.get("/api/v1/usage").json()["tenders"])


def _upload(client):
    from tests.test_t10_orchestrator import ONLV

    with open(ONLV, "rb") as fh:
        return client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )


class TestEntitlementGate:
    def test_flag_on_under_limit_allows_creation(self, entitled_client):
        org = entitled_client.headers["X-Org-Id"]
        _subscribe_active(entitled_client, org, plan="starter")  # 10 included
        _seed_tenders(org, 2)

        r = _upload(entitled_client)
        assert r.status_code == 200, r.text
        assert r.json()["stage"] == "ingested"
        # the SAME counter /api/v1/usage reports moved to 3
        assert _usage_tenders(entitled_client) == 3

    def test_flag_on_at_limit_without_overage_is_402(self, entitled_client, monkeypatch):
        org = entitled_client.headers["X-Org-Id"]
        # plan override: 1 included tender, NO overage pricing
        monkeypatch.setenv(
            "CERTUS_BILLING_PLANS",
            json.dumps(
                {
                    "starter": {
                        "display_name": "Certus Starter",
                        "monthly_amount_cents": 19900,
                        "currency": "eur",
                        "included_tenders": 1,
                        "overage_per_tender_cents": 0,
                    }
                }
            ),
        )
        _subscribe_active(entitled_client, org, plan="starter")
        _seed_tenders(org, 1)  # at the limit already

        r = _upload(entitled_client)
        assert r.status_code == 402, r.text
        detail = r.json()["detail"]
        assert detail["code"] == "tender_limit_reached"
        assert detail["plan"] == "starter"
        assert detail["limit"] == 1
        assert detail["overage_price_cents"] == 0
        # nothing was created
        assert _usage_tenders(entitled_client) == 1

    def test_flag_on_at_limit_with_overage_allowed(self, entitled_client):
        org = entitled_client.headers["X-Org-Id"]
        _subscribe_active(entitled_client, org, plan="starter")  # 10 incl., 49 EUR overage
        _seed_tenders(org, 10)  # exactly at the limit

        r = _upload(entitled_client)
        assert r.status_code == 200, r.text
        assert r.headers.get("x-billing-overage") == "1"
        # allowed creation is visible to the metering push (counter incremented)
        assert _usage_tenders(entitled_client) == 11

    def test_flag_off_creation_unaffected(self, make_app, bootstrap_org):
        """Regression proof: flag OFF (the default) - no subscription, no
        entitlements, creation behaves exactly as before the gate existed."""
        client = make_app()
        client.headers.update({"X-Org-Id": bootstrap_org})
        r = _upload(client)
        assert r.status_code == 200, r.text
        assert r.json()["stage"] == "ingested"
        assert _usage_tenders(client) == 1
        assert "x-billing-overage" not in {k.lower() for k in client.get("/api/v1/usage").headers}

    def test_payment_failed_blocks_creation(self, entitled_client):
        org = entitled_client.headers["X-Org-Id"]
        _subscribe_active(entitled_client, org, plan="starter")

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
        for _ in range(3):  # exhaust the dunning ladder
            _webhook(entitled_client, fail_event)
        body = entitled_client.get("/api/v1/billing/subscription").json()
        assert body["entitlements"]["service_active"] is False

        r = _upload(entitled_client)
        assert r.status_code == 402, r.text
        detail = r.json()["detail"]
        assert detail["code"] == "service_inactive"
        assert _usage_tenders(entitled_client) == 0
