"""PriceRequest - tokenized outreach request (mirrors spec/contracts/supplier.py)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import (
    Base,
    OrgScopedMixin,
    StringArrayType,
    TimestampMixin,
    UpdatedAtMixin,
)
from db.models.enums import PriceRequestStatus, enum_column

if TYPE_CHECKING:
    from db.models.pipeline import PipelineRun
    from db.models.supplier import Supplier
    from db.models.supplier_quote import SupplierQuote
    from db.models.trade_package import TradePackage


class PriceRequest(Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "price_requests"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pipelines.id"), nullable=False, index=True
    )
    package_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("trade_packages.id"), nullable=True
    )
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    #: Opaque single-purpose outreach token (>= 32 chars enforced by the
    #: contract layer, spec/contracts/supplier.py TOKEN_MIN_LEN).
    token: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    disclosed_positions: Mapped[list[str]] = mapped_column(
        StringArrayType, default=list, nullable=False
    )
    status: Mapped[PriceRequestStatus] = mapped_column(
        enum_column(PriceRequestStatus), default=PriceRequestStatus.DRAFT, nullable=False
    )
    due_at: Mapped[datetime | None] = mapped_column(nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(nullable=True)
    opened_at: Mapped[datetime | None] = mapped_column(nullable=True)
    responded_at: Mapped[datetime | None] = mapped_column(nullable=True)
    next_reminder_at: Mapped[datetime | None] = mapped_column(nullable=True)

    pipeline: Mapped[PipelineRun] = relationship(back_populates="price_requests")
    package: Mapped[TradePackage | None] = relationship(back_populates="price_requests")
    supplier: Mapped[Supplier] = relationship(back_populates="price_requests")
    quotes: Mapped[list[SupplierQuote]] = relationship(back_populates="price_request")

    def __repr__(self) -> str:
        return f"<PriceRequest {self.id} status={self.status.value}>"
