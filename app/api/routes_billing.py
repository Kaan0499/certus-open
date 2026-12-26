"""Billing API (WS-1): checkout, subscription state, metering push, webhooks,
customer-portal link. All endpoints org-scoped via the standard tenant
dependency; the whole surface is gated behind the ``billing`` feature flag so
it can be dark-launched per org/env.
"""

from __future__ import annotations

import os
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.billing import (
    BillingError,
    BillingService,
    FakeStripeTransport,
    LiveStripeTransport,
    WebhookSignatureError,
    load_plans,
    stripe_configured,
)
from core.billing.entitlements import evaluate_tender_quota
from core.flags import FlagService
from db.models import Tender
from db.models.billing import UsageReport

from .demo import DEMO_GATE_MESSAGE, is_demo
from .deps import auth_guard, get_current_user, get_session, get_tenant_id
from .security import require_role

router = APIRouter(prefix="/api/v1/billing", tags=["billing"])


def _demo_gate(request: Request) -> None:
    """Refuse billing mutations/webhooks in demo mode (never touch Stripe)."""
    if is_demo(request):
        raise HTTPException(status_code=400, detail=DEMO_GATE_MESSAGE)


def _billing_enabled(request: Request, org_id: str) -> bool:
    flags: FlagService = request.app.state.flags
    return flags.is_enabled("billing", org_id=str(org_id))


def _service(request: Request) -> BillingService:
    """Build the request's BillingService from app state / env.

    Tests pre-set ``app.state.billing_transport_factory`` (fake); production
    falls back to the live transport when STRIPE_SECRET_KEY is configured and
    otherwise uses a no-op fake so endpoints degrade gracefully (503 on use).
    """
    factory = getattr(request.app.state, "billing_transport_factory", None)
    if factory is None:
        if stripe_configured():
            key = os.environ["STRIPE_SECRET_KEY"].strip()
            factory = lambda: LiveStripeTransport(key)  # noqa: E731
        else:
            factory = FakeStripeTransport
    secret = os.environ.get("STRIPE_WEBHOOK_SECRET", "") or getattr(
        request.app.state, "stripe_webhook_secret", ""
    )
    svc = BillingService(factory, webhook_secret=secret)
    return svc


def enforce_tender_quota(
    request: Request,
    response: Response,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
) -> None:
    """Phase B3: plan-limit gate for tender creation (upload + import).

    Zero behavior change while the ``billing`` flag is off (the default): the
    dependency short-circuits before any counting. With the flag ON it allows
    under-quota creation, allows over-quota creation when the plan carries
    overage pricing (tagged via ``X-Billing-Overage`` - the existing metered
    usage push bills it later), and rejects otherwise with a structured 402:

        {"detail": {"code": ..., "plan": ..., "limit": ..., "overage_price_cents": ...}}
    """
    flags: FlagService = request.app.state.flags
    if not flags.is_enabled("billing", org_id=str(org_id)):
        return
    verdict = evaluate_tender_quota(_service(request), session, org_id, enabled=True)
    if not verdict.allowed:
        raise HTTPException(status_code=402, detail=verdict.error_body)
    if verdict.reason == "overage":
        request.state.billing_overage = True
        response.headers["X-Billing-Overage"] = "1"


@router.get("/plans")
def list_plans(_user=Depends(get_current_user)):
    """The public plan catalogue."""
    return {"plans": [p.public() for p in load_plans().values()]}


@router.get("/subscription")
def get_subscription(
    request: Request,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    if not _billing_enabled(request, org_id):
        raise HTTPException(status_code=404, detail="Abrechnung deaktiviert.")
    svc = _service(request)
    sub = svc.get_subscription(session, org_id)

    used = session.scalar(
        select(func.count()).select_from(Tender).where(Tender.org_id == uuid.UUID(str(org_id)))
    )
    ent = svc.compute_entitlements(session, org_id, int(used or 0))
    body = {
        "org_id": str(org_id),
        "plan": sub.plan if sub else "none",
        "status": sub.status if sub else "none",
        "current_period_end": (
            sub.current_period_end.isoformat() if sub and sub.current_period_end else None
        ),
        "dunning": {
            "failed_payment_count": sub.failed_payment_count if sub else 0,
            "next_retry_at": (sub.next_retry_at.isoformat() if sub and sub.next_retry_at else None),
            "exhausted": bool(sub.dunning_exhausted) if sub else False,
        },
        "entitlements": {
            "features": list(ent.features),
            "included_tenders": ent.included_tenders,
            "used_tenders": ent.used_tenders,
            "overage_tenders": ent.overage_tenders,
            "overage_allowed": ent.overage_allowed,
            "service_active": ent.service_active,
        },
    }
    return body


@router.post("/checkout")
def create_checkout(
    request: Request,
    body: dict,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    user: Any | None = Depends(require_role("reviewer")),
):
    """Start a Stripe Checkout subscription session for THIS org.

    REVIEWER+ (F22, security-testing 2026-09-20): subscription billing is an
    operational/financial action; estimators and machine keys must not start
    checkouts. (Currently dark-launched: 404 until the billing flag flips.)
    """
    _demo_gate(request)
    if not _billing_enabled(request, org_id):
        raise HTTPException(status_code=404, detail="Abrechnung deaktiviert.")
    plan = str(body.get("plan", ""))
    email = str(body.get("email", "") or (getattr(user, "email", "") or ""))
    success_url = str(body.get("success_url", ""))
    cancel_url = str(body.get("cancel_url", ""))
    if not plan:
        raise HTTPException(status_code=422, detail="Plan fehlt.")
    try:
        svc = _service(request)
        return svc.start_checkout(
            session,
            org_id=org_id,
            email=email,
            plan=plan,
            success_url=success_url,
            cancel_url=cancel_url,
        )
    except BillingError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None


@router.post("/portal-link")
def portal_link(
    request: Request,
    body: dict,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user: Any | None = Depends(require_role("reviewer")),
):
    """A Stripe customer-portal URL for self-service plan/cancel/invoice."""
    _demo_gate(request)
    if not _billing_enabled(request, org_id):
        raise HTTPException(status_code=404, detail="Abrechnung deaktiviert.")
    return_url = str(body.get("return_url", "")) or "https://app.certus.example"
    try:
        url = _service(request).portal_link(session, org_id=org_id, return_url=return_url)
    except BillingError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from None
    return {"url": url}


@router.post("/usage/report")
def report_usage(
    request: Request,
    counters: dict,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    """Persist (+ optionally push) this org's current usage snapshot.

    Normally invoked by a periodic job; exposed for ops + tests.
    """
    if not _billing_enabled(request, org_id):
        raise HTTPException(status_code=404, detail="Abrechnung deaktiviert.")
    entries = _service(request).record_usage_snapshot(
        session, org_id, {str(k): v for k, v in (counters or {}).items()}
    )
    return {"org_id": str(org_id), "entries": entries}


@router.get("/usage/history")
def usage_history(
    request: Request,
    period: str | None = Query(None, pattern=r"^\d{4}-\d{2}$"),
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user=Depends(auth_guard),
):
    stmt = select(UsageReport).where(UsageReport.org_id == uuid.UUID(str(org_id)))
    if period:
        stmt = stmt.where(UsageReport.period == period)
    rows = session.scalars(stmt.order_by(UsageReport.created_at)).all()
    return {
        "reports": [
            {
                "period": r.period,
                "metric": r.metric,
                "quantity": r.quantity,
                "external_ref": r.external_ref,
            }
            for r in rows
        ]
    }


@router.post("/webhook")
async def webhook(request: Request, session: Session = Depends(get_session)):
    """Stripe webhook receiver. Signature-verified; unknown events ack'd.

    NOTE: intentionally NOT behind the billing flag - once a webhook secret is
    configured, PSP events must always be applied even if the UI flag is off.
    """
    _demo_gate(request)
    payload = await request.body()
    signature = request.headers.get("stripe-signature", "")
    svc = _service(request)
    try:
        summary = svc.handle_webhook(session, payload=payload, signature=signature)
    except WebhookSignatureError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    session.commit()
    return summary


__all__ = ["router"]
