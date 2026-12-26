"""Connection persistence helpers (DB side of the OAuth flow).

All token material is encrypted at rest via :mod:`core.oauth.crypto`; these
helpers are the ONLY writers of the ciphertext columns.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from core.oauth.crypto import decrypt_secret, encrypt_secret

if TYPE_CHECKING:
    from db.models import OAuthConnection

__all__ = ["ConnectionStore"]


class ConnectionStore:
    def __init__(self, env: dict[str, str] | None = None) -> None:
        self._env: dict[str, str] = env if env is not None else dict(os.environ)

    # -- lookups ------------------------------------------------------------
    def get(self, session: Session, org_id: str, provider: str) -> OAuthConnection | None:
        from db.models import OAuthConnection

        return session.scalar(
            select(OAuthConnection).where(
                OAuthConnection.org_id == _uuid(org_id), OAuthConnection.provider == provider
            )
        )

    def ensure(self, session: Session, org_id: str, provider: str) -> OAuthConnection:
        conn = self.get(session, org_id, provider)
        if conn is None:
            import uuid as _uuid_mod

            from db.models import OAuthConnection

            conn = OAuthConnection(org_id=_uuid_mod.UUID(str(org_id)), provider=provider)
            session.add(conn)
            session.flush()
        return conn

    # -- flow transitions ------------------------------------------------------
    def mark_pending(
        self, session: Session, org_id: str, provider: str, *, verifier_encrypted: str
    ) -> None:
        conn = self.ensure(session, org_id, provider)
        conn.status = "pending"
        conn.pkce_verifier_enc = verifier_encrypted
        conn.last_error = None
        session.flush()

    def take_verifier(self, session: Session, org_id: str, provider: str) -> str:
        conn = self.ensure(session, org_id, provider)
        enc = conn.pkce_verifier_enc
        conn.pkce_verifier_enc = None
        return decrypt_secret(enc or "", self._env) if enc else ""

    def mark_connected(
        self,
        session: Session,
        org_id: str,
        provider: str,
        *,
        access_token: str,
        refresh_token: str | None,
        expires_at: datetime | None = None,
        scope: str = "",
        external_account_ref: str = "",
    ) -> None:
        conn = self.ensure(session, org_id, provider)
        conn.status = "connected"
        conn.access_token_enc = encrypt_secret(access_token, self._env)
        if refresh_token:
            conn.refresh_token_enc = encrypt_secret(refresh_token, self._env)
        conn.expires_at = expires_at
        conn.scope = scope
        if external_account_ref:
            conn.external_account_ref = external_account_ref
        session.flush()

    def mark_error(self, session: Session, org_id: str, provider: str, message: str) -> None:
        conn = self.ensure(session, org_id, provider)
        conn.status = "error"
        conn.last_error = message[:500]
        session.flush()

    def disconnect(self, session: Session, org_id: str, provider: str) -> bool:
        conn = self.get(session, org_id, provider)
        if conn is None:
            return False
        conn.status = "disconnected"
        conn.access_token_enc = None
        conn.refresh_token_enc = None
        conn.expires_at = None
        session.flush()
        return True

    # -- runtime access ---------------------------------------------------------
    def access_token(self, session: Session, org_id: str, provider: str) -> str:
        conn = self.get(session, org_id, provider)
        if conn is None or not conn.access_token_enc:
            return ""
        return decrypt_secret(conn.access_token_enc, self._env)


def _uuid(value: str) -> UUID:
    import uuid as _uuid_mod

    return _uuid_mod.UUID(str(value))
