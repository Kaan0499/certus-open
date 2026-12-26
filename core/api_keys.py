"""Per-tenant API keys (M1): issue, resolve, rotate, revoke.

The visible key format is ``certus_<orgshort>_<32hex>`` and is shown to the
caller EXACTLY ONCE (at creation/rotation). At rest only the SHA-256 hex of
the full key is stored (``key_hash``); ``key_prefix`` keeps the first 12
characters of the visible key for display. Keys are org-scoped (RLS-backed,
migration 0014), rotatable and revocable.

Auth seam: resolution happens in ``app/api/deps.py`` - a request carrying
``Authorization: Bearer certus_...`` or ``X-API-Key: certus_...`` resolves to
a machine principal bound to the key's org (scope ``read`` acts as
estimator, ``read_write`` as reviewer; admin surfaces stay human-only).

German error messages: user-visible strings in this repo are German-first.
Pure stdlib + SQLAlchemy (no FastAPI imports), like core/branding.py.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import ApiKey
from spec.contracts.base import utc_now

__all__ = [
    "ALLOWED_SCOPES",
    "API_KEY_PREFIX",
    "ApiKeyError",
    "ApiKeyNotFound",
    "ApiKeyRevoked",
    "find_key",
    "generate_key",
    "hash_key",
    "list_keys",
    "revoke_key",
    "rotate_key",
]

#: Every key starts with this prefix so the auth seam can route the
#: credential to THIS resolver before any JWT/session parsing.
API_KEY_PREFIX = "certus_"

#: Scopes a key may carry; they map onto the UserRole matrix in deps.py.
ALLOWED_SCOPES: frozenset[str] = frozenset({"read", "read_write"})

#: Display prefix length (leading characters of the visible key).
PREFIX_LENGTH = 12


class ApiKeyError(ValueError):
    """Base error for API-key misuse (German message; 4xx at the API)."""


class ApiKeyNotFound(ApiKeyError):
    """The key id does not exist in this org (404 at the API)."""


class ApiKeyRevoked(ApiKeyError):
    """The key is already revoked (409 at the API)."""


def hash_key(key: str) -> str:
    """SHA-256 hex of the full visible key - the ONLY stored form."""
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def generate_key(org_id: str, name: str, scope: str = "read") -> tuple[str, ApiKey]:
    """Build (unpersisted) key material: returns ``(visible_key, ApiKey row)``.

    The visible key is shown EXACTLY ONCE to the caller; only its hash rests.
    Raises ``ApiKeyError`` (ValueError) with a German message on misuse.
    """
    org_uuid = _as_uuid(org_id)
    clean_name = (name or "").strip()
    if not clean_name:
        raise ApiKeyError("Name ist erforderlich.")
    if len(clean_name) > 120:
        raise ApiKeyError("Name darf maximal 120 Zeichen lang sein.")
    clean_scope = (scope or "read").strip()
    if clean_scope not in ALLOWED_SCOPES:
        raise ApiKeyError("scope muss 'read' oder 'read_write' sein.")
    visible = f"{API_KEY_PREFIX}{org_uuid.hex[:8]}_{secrets.token_hex(16)}"
    row = ApiKey(
        org_id=org_uuid,
        name=clean_name,
        key_prefix=visible[:PREFIX_LENGTH],
        key_hash=hash_key(visible),
        scope=clean_scope,
    )
    return visible, row


def find_key(session: Session, full_key: str) -> ApiKey | None:
    """Resolve a full visible key to a LIVE row (or None).

    The lookup goes through the stored hash (indexed; the hash is a one-way
    image of the secret, so no timing side channel exists) with a
    constant-time confirmation compare. Revoked and expired keys resolve to
    None. A hit updates ``last_used_at`` on the given session - it persists
    only if the caller commits (the request transaction).
    """
    candidate = (full_key or "").strip()
    if not candidate.startswith(API_KEY_PREFIX):
        return None
    digest = hash_key(candidate)
    row = session.scalar(select(ApiKey).where(ApiKey.key_hash == digest))
    if row is None or not secrets.compare_digest(str(row.key_hash), digest):
        return None
    if row.revoked_at is not None:
        return None
    if row.expires_at is not None and _is_expired(row.expires_at):
        return None
    row.last_used_at = utc_now()
    session.flush()
    return row


def list_keys(session: Session, org_id: str) -> list[ApiKey]:
    """All keys of one org, newest first (hash material stays on the row)."""
    rows = session.scalars(
        select(ApiKey).where(ApiKey.org_id == _as_uuid(org_id)).order_by(ApiKey.created_at.desc())
    ).all()
    return list(rows)


def revoke_key(session: Session, key_id: str, org_id: str) -> ApiKey:
    """Revoke one key of this org; a second revoke is ``ApiKeyRevoked``."""
    row = _owned_key(session, key_id, org_id)
    if row.revoked_at is not None:
        raise ApiKeyRevoked("Dieser API-Key wurde bereits widerrufen.")
    row.revoked_at = utc_now()
    session.flush()
    return row


def rotate_key(session: Session, key_id: str, org_id: str) -> tuple[str, ApiKey]:
    """Revoke the old key and issue a fresh one with the same name/scope.

    Returns ``(visible_key, new_row)``; the new visible key is shown exactly
    once, the old key is dead immediately.
    """
    old = revoke_key(session, key_id, org_id)
    visible, row = generate_key(str(old.org_id), old.name, old.scope)
    session.add(row)
    session.flush()
    return visible, row


def _owned_key(session: Session, key_id: str, org_id: str) -> ApiKey:
    """The key row if it exists AND belongs to this org (else NotFound)."""
    try:
        kid = _as_uuid(key_id)
    except ApiKeyError as exc:
        raise ApiKeyNotFound("API-Key wurde nicht gefunden.") from exc
    row = session.get(ApiKey, kid)
    if row is None or str(row.org_id) != str(_as_uuid(org_id)):
        # Cross-org ids are indistinguishable from unknown ids (no leak).
        raise ApiKeyNotFound("API-Key wurde nicht gefunden.")
    return row


def _is_expired(expires_at: datetime) -> bool:
    now = utc_now()
    if expires_at.tzinfo is None:  # naive backend (SQLite) storage
        now = now.replace(tzinfo=None)
    return expires_at <= now


def _as_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (ValueError, AttributeError) as exc:
        raise ApiKeyError("org_id muss eine UUID sein.") from exc
