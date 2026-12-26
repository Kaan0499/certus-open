"""Pipeline run state - persists the orchestrator state machine per tender."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin, UpdatedAtMixin
from db.models.enums import PipelineStage, enum_column

if TYPE_CHECKING:
    from db.models.organization import Organization
    from db.models.price_request import PriceRequest
    from db.models.priced_lv import PricedLV
    from db.models.tender import Tender
    from db.models.trade_package import TradePackage


class PipelineRun(Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin):
    __tablename__ = "pipelines"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id"), nullable=False, index=True
    )
    stage: Mapped[PipelineStage] = mapped_column(
        enum_column(PipelineStage), default=PipelineStage.CREATED, nullable=False
    )
    #: Full orchestrator PipelineState as JSON (tender, packages, matches,
    #: requests, quotes, priced_lv, report, ...) for lossless round-trips.
    state_data: Mapped[dict | None] = mapped_column(JsonType, nullable=True)

    organization: Mapped[Organization] = relationship(back_populates="pipelines")
    tender: Mapped[Tender] = relationship(back_populates="pipeline_runs")
    trade_packages: Mapped[list[TradePackage]] = relationship(back_populates="pipeline")
    price_requests: Mapped[list[PriceRequest]] = relationship(back_populates="pipeline")
    priced_lv: Mapped[PricedLV | None] = relationship(back_populates="pipeline")

    def __repr__(self) -> str:
        return f"<PipelineRun {self.id} stage={self.stage.value}>"
