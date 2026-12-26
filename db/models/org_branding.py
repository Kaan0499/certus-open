"""OrgBranding - per-tenant white-label token overrides (WS-6).

One row per org holding ONLY the overrides; anything unset falls back to the
named config theme, then to the built-in Certus default
(see core/branding.py). Same precedence philosophy as feature flags.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, TimestampMixin


class OrgBranding(Base, TimestampMixin):
    __tablename__ = "org_branding"
    __table_args__ = (UniqueConstraint("org_id", name="uq_org_branding_org"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: named base theme from config ("certus", "demo-baumaster", ...)
    theme_name: Mapped[str] = mapped_column(String(60), nullable=False, default="certus")
    #: sparse token overrides: {"product_name": "...", "colors.primary": ...}
    tokens: Mapped[dict | None] = mapped_column(JsonType)

    def __repr__(self) -> str:  # pragma: no cover
        return f"<OrgBranding org={self.org_id} theme={self.theme_name}>"


__all__ = ["OrgBranding"]
