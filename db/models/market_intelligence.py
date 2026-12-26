"""MarketSnapshot - aggregated Austrian construction market statistics.

One row per (period, region, cpv-prefix) slice computed by
``core/osint/market_intel.py``. ``region``/``cpv_code_prefix`` NULL mean "all
Austria" / "all construction" respectively. Global/public table - market
statistics are the same for every tenant.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, TimestampMixin
from spec.contracts.base import utc_now


class MarketSnapshot(Base, TimestampMixin):
    """One aggregated market slice (period + region + cpv prefix)."""

    __tablename__ = "market_intelligence"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    period_start: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    period_end: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    region: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    cpv_code_prefix: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    total_notices: Mapped[int] = mapped_column(default=0, nullable=False)
    total_awards: Mapped[int] = mapped_column(default=0, nullable=False)
    total_award_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    avg_award_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    unique_contractors: Mapped[int] = mapped_column(default=0, nullable=False)
    unique_authorities: Mapped[int] = mapped_column(default=0, nullable=False)
    top_contractors: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    top_authorities: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    # NULL = public/global; set when an org claims or saves the snapshot.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<MarketSnapshot {self.period_start}..{self.period_end} "
            f"region={self.region} cpv={self.cpv_code_prefix}>"
        )
