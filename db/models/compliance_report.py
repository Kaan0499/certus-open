"""ComplianceReport - mirrors spec/contracts/compliance.py (violations JSONB)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, StringArrayType, TimestampMixin
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.export_record import ExportRecord
    from db.models.priced_lv import PricedLV


class ComplianceReport(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "compliance_reports"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    priced_lv_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("priced_lvs.id"), nullable=False, index=True
    )
    tender_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tenders.id"), nullable=False, index=True
    )
    violations: Mapped[list[dict]] = mapped_column(JsonType, default=list, nullable=False)
    #: Computed at write time from the report (any KO => blocked). Never
    #: recomputed ad-hoc: it is the persisted gate verdict.
    export_blocked: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    rules_run: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    priced_lv: Mapped[PricedLV] = relationship(back_populates="compliance_report")
    export_record: Mapped[ExportRecord | None] = relationship(back_populates="compliance_report")

    def __repr__(self) -> str:
        return f"<ComplianceReport {self.id} blocked={self.export_blocked}>"
