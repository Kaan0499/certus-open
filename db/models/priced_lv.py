"""PricedLV - mirrors spec/contracts/priced.py PricedLV (priced_positions JSONB)."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Numeric
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, StringArrayType, TimestampMixin
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.compliance_report import ComplianceReport
    from db.models.export_record import ExportRecord
    from db.models.pipeline import PipelineRun
    from db.models.tender import Tender


class PricedLV(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "priced_lvs"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pipeline_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("pipelines.id"), nullable=False, index=True
    )
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id"), nullable=False, index=True
    )
    priced_positions: Mapped[list[dict]] = mapped_column(JsonType, default=list, nullable=False)
    nettosumme: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=True)
    eventual_summe: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=True)
    umsatzsteuer: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=True)
    bruttosumme: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=True)
    nachlass: Mapped[Decimal] = mapped_column(Numeric(6, 2), nullable=True)
    unpriced_ids: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    pipeline: Mapped[PipelineRun] = relationship(back_populates="priced_lv")
    tender: Mapped[Tender] = relationship()
    compliance_report: Mapped[ComplianceReport | None] = relationship(back_populates="priced_lv")
    export_records: Mapped[list[ExportRecord]] = relationship(back_populates="priced_lv")

    def __repr__(self) -> str:
        return f"<PricedLV {self.id} netto={self.nettosumme}>"
