"""DatasetArtifact - consent-tracked file storage metadata (Phase 3 harness).

Every real .ONLV / supplier reply that arrives (from customers) is
registered here the moment it is uploaded. ``consent_status=pending`` until a
human explicitly grants consent; nothing beyond the owner's own pipeline run
may touch the file while pending.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin
from db.models.enums import ArtifactType, ConsentStatus, Split, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.organization import Organization
    from db.models.user import User


class DatasetArtifact(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "dataset_artifacts"
    __table_args__ = (UniqueConstraint("org_id", "file_sha", name="uq_dataset_artifacts_org_sha"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    artifact_type: Mapped[ArtifactType] = mapped_column(
        enum_column(ArtifactType), nullable=False, index=True
    )
    file_sha: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    consent_status: Mapped[ConsentStatus] = mapped_column(
        enum_column(ConsentStatus), default=ConsentStatus.PENDING, nullable=False, index=True
    )
    consent_obtained_at: Mapped[datetime | None] = mapped_column(nullable=True)
    consent_scope: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    labeled_by: Mapped[str | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    label_json: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    split: Mapped[Split | None] = mapped_column(enum_column(Split), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="dataset_artifacts")
    labeled_by_user: Mapped[User | None] = relationship()

    def __repr__(self) -> str:
        return f"<DatasetArtifact {self.artifact_type.value} consent={self.consent_status.value} v{self.version}>"
