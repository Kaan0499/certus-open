"""Position-level review feedback (pilot) — manual overrides + comments.

``position_overrides`` is the review-flow manual price override: ONE active
override per (org, tender, position) — the unique constraint is the upsert
anchor, so a re-POST updates the active override instead of stacking rows.
Overrides are durable DB rows keyed by the tender UUID so they survive every
re-reconciliation (``Pipeline.apply_position_overrides`` re-applies them on
top of the quote-rebuilt PricedLV).

``position_comments`` is the append-only per-position pilot comment thread.
The author is ALWAYS the acting session user's email (H2: a client-supplied
identity is never trusted).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import CheckConstraint, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin
from spec.contracts.base import utc_now


class PositionOverride(Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin):
    """One active manual price override for an LV position (review flow)."""

    __tablename__ = "position_overrides"
    __table_args__ = (
        UniqueConstraint(
            "org_id",
            "tender_id",
            "position_number",
            name="uq_position_overrides_org_tender_position",
        ),
        CheckConstraint("unit_price > 0", name="ck_position_overrides_unit_price_positive"),
        CheckConstraint(
            "(prior_unit_price IS NULL AND prior_origin IS NULL) "
            "OR (prior_unit_price IS NOT NULL AND prior_origin IS NOT NULL)",
            name="ck_position_overrides_prior_complete",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id"), nullable=False, index=True
    )
    position_number: Mapped[str] = mapped_column(String(64), nullable=False)
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Reviewer email from the acting session (never a client-supplied body).
    created_by: Mapped[str] = mapped_column(String(255), nullable=False)
    # The frozen pre-override priced state, captured at override creation so a
    # DELETE can revert positions with no Preisspiegel selection (vault fills,
    # estimates) to their real prior price.
    prior_unit_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    prior_origin: Mapped[str | None] = mapped_column(String(32), nullable=True)
    prior_reviewed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    prior_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<PositionOverride {self.position_number} ep={self.unit_price}>"


class PositionComment(Base, OrgScopedMixin, TimestampMixin):
    """Append-only per-position pilot comment (author = session user email)."""

    __tablename__ = "position_comments"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id"), nullable=False, index=True
    )
    position_number: Mapped[str] = mapped_column(String(64), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    author: Mapped[str] = mapped_column(String(255), nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    def __repr__(self) -> str:
        return f"<PositionComment {self.position_number} by={self.author}>"


__all__ = ["PositionComment", "PositionOverride"]
