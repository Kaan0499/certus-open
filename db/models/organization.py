"""Organization - the tenant boundary. Every other table has org_id FK."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from db.models.audit_log import AuditLog
    from db.models.dataset_artifact import DatasetArtifact
    from db.models.org_consent import OrgConsent
    from db.models.outbox_entry import OutboxEntryRow
    from db.models.pipeline import PipelineRun
    from db.models.saved_search import SavedSearch
    from db.models.supplier import Supplier
    from db.models.tender import Tender
    from db.models.tender_notice import TenderNotice
    from db.models.user import User


class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    market: Mapped[str] = mapped_column(
        String(16), nullable=False, default="at", server_default="at"
    )
    default_pricing_region: Mapped[str | None] = mapped_column(String(10), nullable=True)
    default_atlas_source: Mapped[str | None] = mapped_column(String(50), nullable=True)

    users: Mapped[list[User]] = relationship(back_populates="organization")
    suppliers: Mapped[list[Supplier]] = relationship(back_populates="organization")
    tenders: Mapped[list[Tender]] = relationship(back_populates="organization")
    pipelines: Mapped[list[PipelineRun]] = relationship(back_populates="organization")
    audit_logs: Mapped[list[AuditLog]] = relationship(back_populates="organization")
    dataset_artifacts: Mapped[list[DatasetArtifact]] = relationship(back_populates="organization")
    tender_notices: Mapped[list[TenderNotice]] = relationship(back_populates="organization")
    outbox_entries: Mapped[list[OutboxEntryRow]] = relationship(back_populates="organization")
    saved_searches: Mapped[list[SavedSearch]] = relationship(back_populates="organization")
    org_consents: Mapped[list[OrgConsent]] = relationship(back_populates="organization")

    def __repr__(self) -> str:
        return f"<Organization {self.slug!r}>"
