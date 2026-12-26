"""ContractorProfile - computed intelligence per resolved contractor.

A denormalized rollup of one entity's award history (built by
``core/osint/profile_builder.py``). Upserted on rebuild; ``computed_at`` marks
freshness. The profile answers: how many awards, how much value, where, in
which sectors, and is this contractor active right now?
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, Float, ForeignKey, Numeric
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, StringArrayType, TimestampMixin
from spec.contracts.base import utc_now


class ContractorProfile(Base, TimestampMixin):
    """Computed contractor intelligence, one row per contractor entity."""

    __tablename__ = "contractor_profiles"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    entity_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("entities.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
        index=True,
    )
    total_awards: Mapped[int] = mapped_column(default=0, nullable=False)
    total_award_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    active_regions: Mapped[list] = mapped_column(StringArrayType, default=list, nullable=False)
    active_cpv_codes: Mapped[list] = mapped_column(StringArrayType, default=list, nullable=False)
    avg_contract_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    median_contract_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    win_rate_estimate: Mapped[float | None] = mapped_column(Float, nullable=True)
    first_award_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    last_award_date: Mapped[date | None] = mapped_column(Date, nullable=True, index=True)
    awards_last_12m: Mapped[int] = mapped_column(default=0, nullable=False)
    value_last_12m: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    # True when the contractor won something in the last 12 months.
    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    profile_data: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    computed_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    # NULL = public/global; set when an org claims or saves the profile.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<ContractorProfile entity={self.entity_id} "
            f"awards={self.total_awards} active={self.is_active}>"
        )
