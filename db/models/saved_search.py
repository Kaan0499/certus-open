"""SavedSearch - org-scoped saved tender searches."""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import JSON, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from db.models.organization import Organization
    from db.models.user import User


class SavedSearch(Base, TimestampMixin):
    """One saved tender search belonging to an org."""

    __tablename__ = "saved_searches"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    filters: Mapped[dict] = mapped_column(JSON, nullable=False, server_default="{}")
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    organization: Mapped[Organization | None] = relationship(back_populates="saved_searches")
    created_by_user: Mapped[User | None] = relationship(back_populates="saved_searches")

    def __repr__(self) -> str:
        return f"<SavedSearch {self.id!r} org={self.org_id} name={self.name!r}>"
