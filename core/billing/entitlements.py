"""Entitlement enforcement (phase B3): the tender-quota gate decision.

The gate compares the org's CURRENT tender usage against the plan allowance
from :meth:`BillingService.compute_entitlements`. Usage is counted EXACTLY the
way the public metering endpoint (``GET /api/v1/usage`` in
``app/api/routes_business.py``) counts it - one plain org-scoped count of the
``tenders`` table - so the gate and the billable metering can never disagree.

This module is HTTP-free (core layer): the FastAPI dependency that turns a
verdict into a 402 lives in ``app/api/routes_billing.py``.

Gate behavior (billing flag ON; flag OFF short-circuits to ALLOWED upstream):

- subscription inactive (``service_active`` false, e.g. dunning exhausted or
  no subscription)  -> DENY, code ``service_inactive``;
- usage under the plan's included tenders -> ALLOWED;
- at/over the limit WITH overage pricing (``overage_per_tender_cents > 0``)
  -> ALLOWED, reason ``overage`` - the creation is tagged so the existing
  metered usage push (``POST /api/v1/billing/usage/report``) bills it;
- at the limit WITHOUT overage pricing -> DENY, code ``tender_limit_reached``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.billing.plans import Plan, get_plan
from core.billing.service import BillingService, Entitlements

__all__ = ["QuotaVerdict", "count_org_tenders", "evaluate_tender_quota"]


@dataclass(frozen=True)
class QuotaVerdict:
    """The gate's decision for ONE tender creation, plus its 402 body if denied."""

    allowed: bool
    #: "" | "overage" | "service_inactive" | "tender_limit_reached"
    reason: str
    ent: Entitlements
    plan: Plan | None

    @property
    def error_body(self) -> dict[str, Any]:
        """The structured 402 payload (mirrored by the web client)."""
        return {
            "code": self.reason,
            "plan": self.ent.plan,
            "limit": self.ent.included_tenders,
            "overage_price_cents": self.plan.overage_per_tender_cents if self.plan else 0,
        }


def count_org_tenders(session: Session, org_id: str) -> int:
    """The tender counter EXACTLY as ``GET /api/v1/usage`` computes it."""
    from db.models import Tender

    ouid = UUID(str(org_id))
    return int(
        session.scalar(select(func.count()).select_from(Tender).where(Tender.org_id == ouid)) or 0
    )


def evaluate_tender_quota(
    service: BillingService,
    session: Session,
    org_id: str,
    *,
    enabled: bool,
) -> QuotaVerdict:
    """Decide ONE tender creation against the org's plan entitlements.

    ``enabled=False`` (billing flag off - the default) always allows, so the
    gate is a no-op until billing is rolled out.
    """
    used = count_org_tenders(session, org_id)
    ent = service.compute_entitlements(session, org_id, used)
    plan = get_plan(ent.plan)
    if not enabled:
        return QuotaVerdict(allowed=True, reason="", ent=ent, plan=plan)
    if not ent.service_active:
        return QuotaVerdict(allowed=False, reason="service_inactive", ent=ent, plan=plan)
    if ent.used_tenders < ent.included_tenders:
        return QuotaVerdict(allowed=True, reason="", ent=ent, plan=plan)
    # At/over the limit: overage pricing keeps the door open (billed later by
    # the existing metered usage push); without it the limit is hard.
    if ent.overage_allowed and plan is not None and plan.overage_per_tender_cents > 0:
        return QuotaVerdict(allowed=True, reason="overage", ent=ent, plan=plan)
    return QuotaVerdict(allowed=False, reason="tender_limit_reached", ent=ent, plan=plan)
