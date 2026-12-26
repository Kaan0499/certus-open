"""TradePackage - mirrors spec/contracts/packaging.py TradePackage (persistable)."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import Float, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, OrgScopedMixin, StringArrayType

if TYPE_CHECKING:
    from db.models.pipeline import PipelineRun
    from db.models.price_request import PriceRequest


class TradePackage(Base, OrgScopedMixin):
    __tablename__ = "trade_packages"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pipelines.id"), nullable=False, index=True
    )
    trade_code: Mapped[str] = mapped_column(String(80), nullable=False)
    trade_label: Mapped[str] = mapped_column(String(120), nullable=False)
    position_ids: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)

    pipeline: Mapped[PipelineRun] = relationship(back_populates="trade_packages")
    price_requests: Mapped[list[PriceRequest]] = relationship(back_populates="package")

    def __repr__(self) -> str:
        return f"<TradePackage {self.trade_code!r} ({len(self.position_ids)} positions)>"
