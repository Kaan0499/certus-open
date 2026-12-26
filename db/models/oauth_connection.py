"""OAuthConnection - per-org provider connection with ENCRYPTED tokens."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, TimestampMixin
from spec.contracts.base import utc_now


class OAuthConnection(Base, TimestampMixin):
    """One row per (org, provider).

    ``access_token_enc``/``refresh_token_enc`` hold Fernet ciphertext ONLY -
    plaintext tokens never touch this table (see core/oauth/crypto.py).
    ``pkce_verifier_enc`` keeps the in-flight verifier between the connect
    redirect and the callback so the flow survives stateless workers.
    """

    __tablename__ = "oauth_connections"
    __table_args__ = (UniqueConstraint("org_id", "provider", name="uq_oauth_org_provider"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    org_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(50), nullable=False)
    #: disconnected | pending | connected | error
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="disconnected")
    access_token_enc: Mapped[str | None] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    pkce_verifier_enc: Mapped[str | None] = mapped_column(Text)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    scope: Mapped[str | None] = mapped_column(String(500))
    external_account_ref: Mapped[str | None] = mapped_column(String(200))
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utc_now, onupdate=utc_now
    )

    def __repr__(self) -> str:  # pragma: no cover
        return f"<OAuthConnection {self.provider} org={self.org_id} {self.status}>"


__all__ = ["OAuthConnection"]
