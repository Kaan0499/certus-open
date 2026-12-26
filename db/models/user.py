"""User - matches Supabase auth.users.id; belongs to exactly one org."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Boolean, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, OrgScopedMixin, TimestampMixin
from db.models.enums import UserRole, enum_column
from spec.contracts.base import new_id

if TYPE_CHECKING:
    from db.models.export_record import ExportRecord
    from db.models.organization import Organization
    from db.models.saved_search import SavedSearch
    from db.models.tender import Tender


class User(Base, OrgScopedMixin, TimestampMixin):
    """Application user.

    The ``id`` is a stable string id (``usr_`` prefix) so the external user id
    format is preserved across the consolidation. ``password_hash`` holds an
    argon2id PHC string; ``auth_version`` supports server-side JWT revocation
    (logout bumps it, invalidating previously issued tokens).
    """

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("usr"))
    email: Mapped[str] = mapped_column(String(254), unique=True, nullable=False, index=True)
    full_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    role: Mapped[UserRole] = mapped_column(
        enum_column(UserRole), default=UserRole.ESTIMATOR, nullable=False
    )
    #: argon2id PHC string; never returned to clients.
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: bumped on logout/password change to revoke issued JWTs.
    auth_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_login_at: Mapped[datetime | None] = mapped_column(nullable=True)
    #: Team management (B2): deactivated members cannot sign in and their
    #: issued sessions die (auth_version bump on deactivation).
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )

    organization: Mapped[Organization] = relationship(back_populates="users")
    uploaded_tenders: Mapped[list[Tender]] = relationship(back_populates="uploaded_by_user")
    approved_exports: Mapped[list[ExportRecord]] = relationship(back_populates="approved_by_user")
    saved_searches: Mapped[list[SavedSearch]] = relationship(back_populates="created_by_user")

    def __repr__(self) -> str:
        return f"<User {self.email!r} org={self.org_id}>"
