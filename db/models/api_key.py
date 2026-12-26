"""ApiKey - per-tenant machine-to-machine credentials (M1).

One row per issued key. The visible key (``certus_<orgshort>_<32hex>``) is
shown to the caller EXACTLY ONCE at creation/rotation; at rest only the
SHA-256 hex of the full key is stored (``key_hash``) - plaintext never
touches this table (same discipline as OAuthConnection's Fernet tokens and
TeamInvite's one-time token hash). ``key_prefix`` keeps the first characters
of the visible key for UI display only.

Lifecycle: ``revoked_at`` (revoke) and ``expires_at`` (expiry) both make the
key unusable; ``last_used_at`` records successful authentication. Org
isolation via OrgScopedMixin (repository filter + RLS policies in 0014).
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, String
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, OrgScopedMixin, TimestampMixin


class ApiKey(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "api_keys"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    #: first 12 chars of the visible key - display only, never a secret
    key_prefix: Mapped[str] = mapped_column(String(20), nullable=False)
    #: sha256 hex of the FULL visible key - the only stored form of the secret
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: read | read_write
    scope: Mapped[str] = mapped_column(String(20), nullable=False, default="read")
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    def __repr__(self) -> str:  # pragma: no cover
        return f"<ApiKey {self.key_prefix} org={self.org_id} scope={self.scope}>"


__all__ = ["ApiKey"]
