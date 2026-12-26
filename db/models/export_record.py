"""ExportRecord - export audit with the mandatory human-approval gate.

The gate is enforced at write time (see core/persistence/export_store.py):
an export record can only be created with ``approved_by`` set. ``approved_by
IS NULL`` is the NOT-approved state - the export never happened.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, OrgScopedMixin, TimestampMixin
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.compliance_report import ComplianceReport
    from db.models.priced_lv import PricedLV
    from db.models.user import User


class ExportRecord(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "export_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    priced_lv_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("priced_lvs.id"), nullable=False, index=True
    )
    compliance_report_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("compliance_reports.id"), nullable=False, index=True
    )
    #: NULL means NOT approved => the export never happened (the gate).
    approved_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(nullable=True)
    file_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    round_trip_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    exported_at: Mapped[datetime | None] = mapped_column(nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    priced_lv: Mapped[PricedLV] = relationship(back_populates="export_records")
    compliance_report: Mapped[ComplianceReport] = relationship(back_populates="export_record")
    approved_by_user: Mapped[User | None] = relationship(back_populates="approved_exports")

    def __repr__(self) -> str:
        return f"<ExportRecord {self.id} approved={self.approved_by is not None}>"
