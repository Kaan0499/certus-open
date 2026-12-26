"""FeatureFlag - per-organization (or global) boolean rollout rows.

Global overrides use ``org_id IS NULL``; per-org rows win over the global row,
environment variables win over everything (ops kill-switch).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base
from spec.contracts.base import utc_now

if TYPE_CHECKING:  # pragma: no cover
    pass


class FeatureFlag(Base):
    __tablename__ = "feature_flags"
    __table_args__ = (UniqueConstraint("name", "org_id", name="uq_feature_flags_name_org"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    #: NULL = global default override; otherwise the org this applies to.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"),
        nullable=True,
    )
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<FeatureFlag {self.name} org={self.org_id}={self.enabled}>"
