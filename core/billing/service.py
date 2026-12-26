"""Billing service: subscriptions, metering, webhooks, dunning, entitlements.

Design rules
------------
- **PSP behind a transport.** Every Stripe touch goes through
  :class:`StripeTransport`. Production wires :class:`LiveStripeTransport`
  (needs ``STRIPE_SECRET_KEY``); tests inject :class:`FakeStripeTransport`.
  No business logic imports the stripe SDK directly.
- **State only from webhooks.** Subscription status is written exclusively by
  verified webhook events (or explicit admin action) - never inferred.
- **Webhooks are authenticated by signature.** ``verify_webhook_signature``
  implements Stripe's v1 scheme (HMAC-SHA256 over ``"<t>.<payload>"``)
  against ``STRIPE_WEBHOOK_SECRET``; a bad/missing/replayed signature is a
  typed rejection.
- **Dunning is a ladder.** ``invoice.payment_failed`` advances the retry
  schedule (day 3 / day 7 / day 14); after the final failure the subscription
  is marked ``dunning_exhausted`` so the app can suspend paid features.
  ``payment_succeeded`` resets the ladder.
- **Entitlements are computed, not stored**: plan allowance vs the SAME usage
  counters the public metering endpoint (``/api/v1/usage``) reports.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, cast

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.billing.plans import Plan, get_plan

if TYPE_CHECKING:
    from db.models.billing import Subscription

__all__ = [
    "DUNNING_LADDER_DAYS",
    "USAGE_METRICS",
    "BillingError",
    "BillingService",
    "CheckoutSession",
    "Entitlements",
    "FakeStripeTransport",
    "LiveStripeTransport",
    "PortalSession",
    "StripeTransport",
    "WebhookSignatureError",
    "dunning_ladder",
    "period_now",
    "sign_webhook_payload",
    "verify_webhook_signature",
]


class BillingError(Exception):
    """Typed billing failure (no bare HTTP in the domain layer)."""


class WebhookSignatureError(BillingError):
    """The webhook's Stripe-signature header failed verification."""


def period_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m")


#: days until each retry after a failed payment (index = failure count - 1).
DUNNING_LADDER_DAYS = (3, 7, 14)


def dunning_ladder(failure_count: int) -> int:
    """Days until the NEXT retry for the Nth consecutive failure."""
    idx = min(max(failure_count, 1), len(DUNNING_LADDER_DAYS)) - 1
    return DUNNING_LADDER_DAYS[idx]


def verify_webhook_signature(
    payload: bytes,
    sig_header: str,
    secret: str,
    *,
    tolerance_seconds: int = 300,
    now: float | None = None,
) -> bool:
    """Verify Stripe's signed-header scheme exactly as documented.

    Header format: ``t=<unix_ts>,v1=<hex_hmac>`` where
    ``hmac = HMAC_SHA256(secret, b"<t>.<payload>")``. The timestamp must be
    within tolerance (replay protection).
    """
    if not secret or not sig_header:
        return False
    parts: dict[str, str] = {}
    for chunk in sig_header.split(","):
        k, _, v = chunk.strip().partition("=")
        parts[k.strip()] = v.strip()
    t = parts.get("t", "")
    v1 = parts.get("v1", "")
    if not t or not v1:
        return False
    try:
        ts = int(t)
    except ValueError:
        return False
    current = now if now is not None else datetime.now(UTC).timestamp()
    if abs(current - ts) > tolerance_seconds:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


def sign_webhook_payload(payload: bytes, secret: str, timestamp: int) -> str:
    """Produce a valid Stripe-style signature header (tests/fixtures)."""
    digest = hmac.new(
        secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256
    ).hexdigest()
    return f"t={timestamp},v1={digest}"


# ---------------------------------------------------------------------------
# Transport seam
# ---------------------------------------------------------------------------
@dataclass
class CheckoutSession:
    url: str
    session_id: str


@dataclass
class PortalSession:
    url: str


class StripeTransport:
    """What Certus needs from the PSP. Implement per environment."""

    def create_checkout_session(
        self,
        *,
        customer_email: str,
        price_id: str,
        success_url: str,
        cancel_url: str,
        org_ref: str,
        trial_days: int = 0,
    ) -> CheckoutSession:  # pragma: no cover - interface
        raise NotImplementedError

    def create_portal_session(
        self,
        customer_id: str,
        return_url: str,
    ) -> PortalSession:  # pragma: no cover - interface
        raise NotImplementedError

    def report_usage(
        self,
        subscription_item_id: str,
        quantity_delta: int,
        *,
        idempotency_key: str,
    ) -> str:  # pragma: no cover - interface
        """Report one metered datapoint; returns the PSP usage-record id."""
        raise NotImplementedError


class LiveStripeTransport(StripeTransport):
    """Real Stripe API calls (TEST or LIVE key). Requires the `stripe` SDK."""

    def __init__(self, api_key: str):
        self._api_key = api_key

    def _stripe(self) -> Any:  # dynamically imported optional stripe SDK
        import stripe  # local import: only the live transport touches the SDK

        stripe.api_key = self._api_key
        return stripe

    def create_checkout_session(
        self,
        *,
        customer_email: str,
        price_id: str,
        success_url: str,
        cancel_url: str,
        org_ref: str,
        trial_days: int = 0,
    ) -> CheckoutSession:
        stripe = self._stripe()
        sub_data: dict[str, Any] = {"metadata": {"org_ref": org_ref}}
        if trial_days > 0:
            sub_data["trial_period_days"] = trial_days
        sess = stripe.checkout.Session.create(
            mode="subscription",
            customer_email=customer_email,
            line_items=[{"price": price_id, "quantity": 1}],
            success_url=success_url,
            cancel_url=cancel_url,
            client_reference_id=org_ref,
            subscription_data=sub_data,
        )
        return CheckoutSession(url=sess.url, session_id=sess.id)

    def create_portal_session(self, customer_id: str, return_url: str) -> PortalSession:
        sess = self._stripe().billing_portal.Session.create(
            customer=customer_id, return_url=return_url
        )
        return PortalSession(url=sess.url)

    def report_usage(
        self, subscription_item_id: str, quantity_delta: int, *, idempotency_key: str
    ) -> str:
        rec = self._stripe().SubscriptionItem.create_usage_record(
            subscription_item=subscription_item_id,
            quantity=quantity_delta,
            timestamp=int(datetime.now(UTC).timestamp()),
            idempotency_key=idempotency_key,
        )
        return str(rec.id)


class FakeStripeTransport(StripeTransport):
    """In-memory test double recording every call; deterministic URLs."""

    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.usage_records: list[dict[str, Any]] = []
        self._n = 0

    def _next_id(self, prefix: str) -> str:
        self._n += 1
        return f"{prefix}_test_{self._n}"

    def create_checkout_session(
        self,
        *,
        customer_email: str,
        price_id: str,
        success_url: str,
        cancel_url: str,
        org_ref: str,
        trial_days: int = 0,
    ) -> CheckoutSession:
        sid = self._next_id("cs")
        self.calls.append(("checkout", customer_email, price_id, org_ref))
        return CheckoutSession(url=f"https://checkout.stripe.test/c/pay/{sid}", session_id=sid)

    def create_portal_session(self, customer_id: str, return_url: str) -> PortalSession:
        self.calls.append(("portal", customer_id, return_url))
        return PortalSession(url=f"https://billing.stripe.test/session/{customer_id}")

    def report_usage(
        self, subscription_item_id: str, quantity_delta: int, *, idempotency_key: str
    ) -> str:
        rid = self._next_id("ur")
        self.calls.append(("usage", subscription_item_id, quantity_delta))
        self.usage_records.append(
            {
                "id": rid,
                "item": subscription_item_id,
                "quantity": quantity_delta,
                "idempotency_key": idempotency_key,
            }
        )
        return rid


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------
USAGE_METRICS = (
    "tenders",
    "pipeline_runs",
    "quotes_received",
    "priced_lines",
    "audit_events",
)

#: env var holding per-plan metered subscription item ids (JSON).
SUBSCRIPTION_ITEM_IDS_ENV = "STRIPE_SUBSCRIPTION_ITEM_IDS"


@dataclass
class Entitlements:
    plan: str
    status: str
    features: tuple[str, ...]
    included_tenders: int
    used_tenders: int
    overage_tenders: int
    overage_allowed: bool
    dunning_exhausted: bool

    @property
    def service_active(self) -> bool:
        """True when the org may use paid features right now."""
        if self.dunning_exhausted and self.status != "active":
            return False
        return self.status in ("trialing", "active")


def _uuid(value: str) -> uuid.UUID:
    return uuid.UUID(str(value))


def _load_json_env(name: str) -> dict | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


class BillingService:
    """All subscription/metering state transitions. DB-first, PSP-second."""

    def __init__(
        self,
        transport_factory: Callable[[], StripeTransport],
        *,
        webhook_secret: str | None = None,
    ):
        self._transport_factory = transport_factory
        self._webhook_secret = (
            webhook_secret
            if webhook_secret is not None
            else os.environ.get("STRIPE_WEBHOOK_SECRET", "")
        )

    # -- reads --------------------------------------------------------------
    def get_subscription(
        self,
        session: Session,
        org_id: str,
    ) -> Subscription | None:
        from db.models.billing import Subscription

        result = session.scalar(select(Subscription).where(Subscription.org_id == _uuid(org_id)))
        return cast(Subscription | None, result)

    def ensure_subscription_row(self, session: Session, org_id: str) -> Subscription:
        from db.models.billing import Subscription

        sub = self.get_subscription(session, org_id)
        if sub is None:
            sub = Subscription(org_id=_uuid(org_id))
            session.add(sub)
            session.flush()
        return sub

    # -- subscribe flow -------------------------------------------------------
    def start_checkout(
        self,
        session: Session,
        *,
        org_id: str,
        email: str,
        plan: str,
        success_url: str,
        cancel_url: str,
    ) -> dict:
        p = get_plan(plan)
        if p is None or not p.stripe_price_id:
            raise BillingError(f"plan_not_configured:{plan}")
        self.ensure_subscription_row(session, org_id)
        cs = self._transport_factory().create_checkout_session(
            customer_email=email,
            price_id=p.stripe_price_id,
            success_url=success_url,
            cancel_url=cancel_url,
            org_ref=str(org_id),
        )
        return {"url": cs.url, "session_id": cs.session_id}

    # -- portal link ----------------------------------------------------------
    def portal_link(self, session: Session, *, org_id: str, return_url: str) -> str:
        sub = self.get_subscription(session, org_id)
        if sub is None or not sub.stripe_customer_id:
            raise BillingError("no_stripe_customer")
        ps = self._transport_factory().create_portal_session(sub.stripe_customer_id, return_url)
        return ps.url

    # -- metering ---------------------------------------------------------------
    def record_usage_snapshot(
        self,
        session: Session,
        org_id: str,
        counters: dict[str, int],
        *,
        push_to_psp: bool = True,
    ) -> list[dict]:
        """Persist this month's counter snapshot; optionally push to the PSP.

        Idempotent per (org, period, metric): re-reporting UPDATES the stored
        quantity instead of duplicating rows. Returns per-metric entries with
        the billable overage beyond the plan's tender allowance.
        """
        from db.models.billing import UsageReport

        period = period_now()
        sub = self.get_subscription(session, org_id)
        plan_name = sub.plan if sub is not None else "none"
        plan: Plan | None = get_plan(plan_name)
        out: list[dict] = []
        for metric, qty in counters.items():
            if metric not in USAGE_METRICS or not isinstance(qty, int) or qty < 0:
                continue
            row = session.scalar(
                select(UsageReport).where(
                    UsageReport.org_id == _uuid(org_id),
                    UsageReport.period == period,
                    UsageReport.metric == metric,
                )
            )
            previous = row.quantity if row is not None else 0
            billable = 0
            if plan is not None and metric == "tenders" and qty > plan.included_tenders:
                billable = qty - plan.included_tenders
            if row is None:
                row = UsageReport(org_id=_uuid(org_id), period=period, metric=metric, quantity=qty)
                session.add(row)
            else:
                row.quantity = qty
            row.meta = {
                "billable_overage": billable,
                "plan": plan_name,
                "delta_since_last_report": qty - previous,
            }
            out.append(
                {
                    "metric": metric,
                    "quantity": qty,
                    "delta": qty - previous,
                    "billable_overage": billable,
                }
            )
        session.flush()

        # Push overage to the PSP only for real subscriptions with a metered item.
        if push_to_psp and sub is not None and sub.stripe_subscription_id:
            item_ids = _load_json_env(SUBSCRIPTION_ITEM_IDS_ENV) or {}
            item_id = item_ids.get(plan_name)
            if item_id:
                total_overage = max(sum(e["billable_overage"] for e in out), 0)
                ref = self._transport_factory().report_usage(
                    item_id, total_overage, idempotency_key=f"{org_id}:{period}:tenders"
                )
                tender_row = next((e for e in out if e["metric"] == "tenders"), None)
                if tender_row is not None:
                    rrow = session.scalar(
                        select(UsageReport).where(
                            UsageReport.org_id == _uuid(org_id),
                            UsageReport.period == period,
                            UsageReport.metric == "tenders",
                        )
                    )
                    if rrow is not None:
                        rrow.external_ref = ref
                        session.flush()
        return out

    # -- entitlements -------------------------------------------------------------
    def compute_entitlements(
        self,
        session: Session,
        org_id: str,
        used_tenders: int,
    ) -> Entitlements:
        sub = self.get_subscription(session, org_id)
        status = sub.status if sub is not None else "none"
        plan_name = sub.plan if sub is not None else "none"
        plan = get_plan(plan_name)
        features: tuple[str, ...] = ()
        included = 0
        overage_allowed = True
        if plan is not None:
            features = plan.features
            included = plan.included_tenders
            overage_allowed = plan.overage_per_tender_cents > 0
        return Entitlements(
            plan=plan_name,
            status=status,
            features=features,
            included_tenders=included,
            used_tenders=max(used_tenders, 0),
            overage_tenders=max((used_tenders - included), 0),
            overage_allowed=overage_allowed,
            dunning_exhausted=bool(sub.dunning_exhausted) if sub else False,
        )

    # -- webhooks -----------------------------------------------------------------
    #: event types this handler understands; everything else is ack'd (200)
    #: but ignored - unknown events must never fail the endpoint.
    HANDLED_EVENTS = frozenset(
        {
            "invoice.payment_succeeded",
            "invoice.payment_failed",
            "customer.subscription.updated",
            "customer.subscription.deleted",
            "checkout.session.completed",
        }
    )

    def handle_webhook(self, session: Session, *, payload: bytes, signature: str) -> dict:
        """Verify + apply one webhook event. Returns an application summary."""
        secret = self._webhook_secret
        if not secret:
            raise WebhookSignatureError("webhook_secret_not_configured")
        if not verify_webhook_signature(payload, signature, secret):
            raise WebhookSignatureError("invalid_signature")
        try:
            event = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise WebhookSignatureError(f"malformed_payload:{exc}") from None
        etype = str(event.get("type", ""))
        if etype not in self.HANDLED_EVENTS:
            return {"handled": False, "type": etype}
        data = (event.get("data") or {}).get("object") or {}
        org_ref = (
            ((data.get("metadata") or {}).get("org_ref")) or data.get("client_reference_id") or ""
        )
        handler = getattr(self, f"_on_{etype.replace('.', '_')}")
        summary: dict[str, Any] = handler(session, data, org_ref)
        summary.update({"handled": True, "type": etype})
        return summary

    # individual handlers (private but test-visible via handle_webhook)
    def _resolve_sub(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> Subscription | None:
        from db.models.billing import Subscription

        sub: Subscription | None = None
        if org_ref:
            sub = session.scalar(select(Subscription).where(Subscription.org_id == _uuid(org_ref)))
        if sub is None:
            ext_sub_id = data.get("subscription") or data.get("id")
            if ext_sub_id:
                sub = session.scalar(
                    select(Subscription).where(Subscription.stripe_subscription_id == ext_sub_id)
                )
        if sub is None and data.get("customer"):
            sub = session.scalar(
                select(Subscription).where(Subscription.stripe_customer_id == data["customer"])
            )
        return sub

    def _on_checkout_session_completed(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> dict[str, Any]:
        if not org_ref:
            return {"applied": False, "reason": "unknown_org"}
        # The buyer completed checkout: the local row may legitimately not
        # exist yet - create it rather than dropping the event.
        sub = self.ensure_subscription_row(session, str(org_ref))
        sub.stripe_customer_id = data.get("customer") or sub.stripe_customer_id
        sid = data.get("subscription")
        if sid:
            sub.stripe_subscription_id = sid
        return {"applied": True}

    def _on_invoice_payment_succeeded(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> dict[str, Any]:
        sub = self._resolve_sub(session, data, org_ref)
        if sub is None:
            return {"applied": False, "reason": "unknown_org"}
        sub.status = "active"
        sub.failed_payment_count = 0
        sub.first_failed_at = None
        sub.next_retry_at = None
        sub.dunning_exhausted = False
        return {"applied": True}

    def _on_invoice_payment_failed(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> dict[str, Any]:
        from spec.contracts.base import utc_now

        sub = self._resolve_sub(session, data, org_ref)
        if sub is None:
            return {"applied": False, "reason": "unknown_org"}
        sub.status = "past_due"
        sub.failed_payment_count = (sub.failed_payment_count or 0) + 1
        now = utc_now()
        if sub.first_failed_at is None:
            sub.first_failed_at = now
        days = dunning_ladder(sub.failed_payment_count)
        sub.next_retry_at = now + timedelta(days=days)
        if sub.failed_payment_count >= len(DUNNING_LADDER_DAYS):
            sub.dunning_exhausted = True
        return {
            "applied": True,
            "failure_count": sub.failed_payment_count,
            "next_retry_in_days": days,
        }

    def _apply_subscription_state(self, sub: Subscription, data: dict[str, Any]) -> None:
        items = (data.get("items") or {}).get("data") or []
        price_id = ""
        if items:
            price_id = ((items[0] or {}).get("price") or {}).get("id", "")
        if price_id:
            plans = {p.stripe_price_id: name for name, p in _plans_by_price().items()}
            sub.plan = plans.get(price_id, sub.plan)
        status = str(data.get("status") or "").strip()
        if status:
            sub.status = status
        cpe = data.get("current_period_end")
        if cpe:
            sub.current_period_end = datetime.fromtimestamp(int(cpe), tz=UTC)

    def _on_customer_subscription_updated(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> dict[str, Any]:
        sub = self._resolve_sub(session, data, org_ref)
        if sub is None:
            return {"applied": False, "reason": "unknown_org"}
        if data.get("id"):
            sub.stripe_subscription_id = data["id"]
        if data.get("customer"):
            sub.stripe_customer_id = data["customer"]
        self._apply_subscription_state(sub, data)
        return {"applied": True}

    def _on_customer_subscription_deleted(
        self, session: Session, data: dict[str, Any], org_ref: str
    ) -> dict[str, Any]:
        sub = self._resolve_sub(session, data, org_ref)
        if sub is None:
            return {"applied": False, "reason": "unknown_org"}
        sub.status = "canceled"
        return {"applied": True}


def _plans_by_price() -> dict:
    """price_id -> plan map (imported lazily to keep env reads late)."""
    from core.billing.plans import load_plans

    return load_plans()
