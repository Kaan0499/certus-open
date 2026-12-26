"""Tender - parsed .ONLV record; parsed_data holds the full StructuredTender."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin
from db.models.enums import MasterLibrary, TenderStatus, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.organization import Organization
    from db.models.pipeline import PipelineRun
    from db.models.user import User


class Tender(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "tenders"
    __table_args__ = (
        # One source file per org: the same .ONLV may only be uploaded once.
        UniqueConstraint("org_id", "source_file_sha", name="uq_tenders_org_source_sha"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    source_file_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    master_library: Mapped[MasterLibrary | None] = mapped_column(
        enum_column(MasterLibrary), nullable=True
    )
    status: Mapped[TenderStatus] = mapped_column(
        enum_column(TenderStatus), default=TenderStatus.UPLOADED, nullable=False
    )
    parsed_data: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    source_file_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="tenders")
    uploaded_by_user: Mapped[User | None] = relationship(back_populates="uploaded_tenders")
    pipeline_runs: Mapped[list[PipelineRun]] = relationship(back_populates="tender")

    def __repr__(self) -> str:
        return f"<Tender {self.title!r} status={self.status.value}>"
