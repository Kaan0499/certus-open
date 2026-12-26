"""SupplierQuote - mirrors spec/contracts/supplier.py SupplierQuote (items as JSONB)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin
from db.models.enums import QuoteStatus, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.price_request import PriceRequest
    from db.models.supplier import Supplier


class SupplierQuote(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "supplier_quotes"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    price_request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("price_requests.id"), nullable=False, index=True
    )
    supplier_id: Mapped[str] = mapped_column(ForeignKey("suppliers.id"), nullable=False, index=True)
    raw_artifact_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[QuoteStatus] = mapped_column(
        enum_column(QuoteStatus), default=QuoteStatus.RECEIVED, nullable=False
    )
    currency: Mapped[str] = mapped_column(String(3), default="EUR", nullable=False)
    valid_until: Mapped[datetime | None] = mapped_column(nullable=True)
    items: Mapped[list[dict]] = mapped_column(JsonType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    price_request: Mapped[PriceRequest] = relationship(back_populates="quotes")
    supplier: Mapped[Supplier] = relationship(back_populates="quotes")

    def __repr__(self) -> str:
        return f"<SupplierQuote {self.id} status={self.status.value}>"
