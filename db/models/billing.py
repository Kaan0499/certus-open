"""Billing persistence: subscriptions + reported usage per org.

One subscription row per org (``uq`` on org_id); usage reports are append-only
evidence of what was sent to the PSP (Stripe) so metering is auditable even
when the PSP is unreachable at report time.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin

if TYPE_CHECKING:  # pragma: no cover
    pass


class Subscription(Base, OrgScopedMixin, TimestampMixin):
    """The org's commercial relationship with Certus (PSP-backed).

    ``status`` mirrors the PSP lifecycle (trialing/active/past_due/canceled/
    incomplete) - it is ONLY written by webhook handling or explicit admin
    action, never inferred locally, so billing state cannot drift into a
    fiction. Dunning columns track the retry ladder driven by
    ``invoice.payment_failed`` webhooks.
    """

    __tablename__ = "billing_subscriptions"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    plan: Mapped[str] = mapped_column(String(50), nullable=False, default="none")
    #: trialing | active | past_due | canceled | incomplete | none
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="none")
    stripe_customer_id: Mapped[str | None] = mapped_column(String(120))
    stripe_subscription_id: Mapped[str | None] = mapped_column(String(120), index=True)
    current_period_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # --- dunning ---
    failed_payment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    first_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: True once the dunning ladder exhausted itself (service suspended).
    dunning_exhausted: Mapped[bool] = mapped_column(nullable=False, default=False)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<Subscription org={self.org_id} plan={self.plan} status={self.status}>"


class UsageReport(Base, OrgScopedMixin, TimestampMixin):
    """One metering datapoint pushed to the PSP (append-only audit trail).

    ``quantity`` is the counter value observed at ``reported_at``; the delta to
    the previous report is what was actually invoiced as overage. Kept locally
    FIRST so an outage never loses billable events.
    """

    __tablename__ = "billing_usage_reports"
    __table_args__ = (
        UniqueConstraint("org_id", "period", "metric", name="uq_usage_report_org_period_metric"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    #: e.g. "2026-08"
    period: Mapped[str] = mapped_column(String(7), nullable=False)
    #: tenders | pipeline_runs | quotes_received | priced_lines | audit_events
    metric: Mapped[str] = mapped_column(String(50), nullable=False)
    quantity: Mapped[int] = mapped_column(Integer, nullable=False)
    #: free-form PSP reference (usage record id) for reconciliation.
    external_ref: Mapped[str | None] = mapped_column(String(200), nullable=True)
    meta: Mapped[dict | None] = mapped_column(JsonType, nullable=True)


__all__ = ["Subscription", "UsageReport"]
