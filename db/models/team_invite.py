"""TeamInvite - an outstanding ADMIN invitation to join an org with a role.

Phase B2 (multi-seat teams): an ADMIN invites an email address with a role
(``UserRole``); the invitee accepts with the one-time token, which creates
the user row (the membership - users belong to exactly one org) with that
role. Tokens are stored HASHED (sha256 hex); the raw token exists only in
the invite email and the single POST response.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, OrgScopedMixin, TimestampMixin
from db.models.enums import UserRole, enum_column
from spec.contracts.base import new_id


class TeamInvite(Base, OrgScopedMixin, TimestampMixin):
    """One invite e-mail for one org.

    ``status`` is pending | accepted | revoked (plain VARCHAR - a three-state
    lifecycle, not a domain enum). ``token_hash`` is the sha256 hex of the
    one-time accept token; ``expires_at`` gates acceptance server-side.
    """

    __tablename__ = "team_invites"

    id: Mapped[str] = mapped_column(String(64), primary_key=True, default=lambda: new_id("inv"))
    email: Mapped[str] = mapped_column(String(254), nullable=False, index=True)
    role: Mapped[UserRole] = mapped_column(
        enum_column(UserRole), default=UserRole.ESTIMATOR, nullable=False
    )
    #: sha256 hex of the one-time accept token (the raw token is never stored).
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    invited_by: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def __repr__(self) -> str:
        return f"<TeamInvite {self.email!r} org={self.org_id} status={self.status!r}>"
