"""DB-backed authentication: argon2id hashing + stateless JWT sessions.

Security truth for Certus:

- Passwords are hashed with **argon2id** and stored as PHC strings on the
  ``users`` row (``password_hash``). Plaintext never leaves this module.
- Sessions are **stateless JWTs** signed with HS256; they travel as the
  HttpOnly ``certus_session`` cookie or an ``Authorization: Bearer`` header.
- Server-side revocation (M2): every JWT carries the user's current
  ``auth_version``; logout bumps it, so previously issued tokens are
  rejected by ``deps.get_current_user`` even though the signature is valid.
- Users persist in Postgres (``db.models.User``). Self-service registration
  creates a FRESH organization per account - the registrant owns their own
  silo and can never read another account's data.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any

import argon2
import jwt as jwtlib
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import Organization, User
from db.models.enums import UserRole
from spec.contracts.base import new_id

#: Session cookie name shared with deps/routes_auth.
SESSION_COOKIE = "certus_session"

_HASHER = argon2.PasswordHasher()

_ALGORITHM = "HS256"

_logger = logging.getLogger("certus.auth")

#: Plain-HTTP-under-production-env is a deployment smell worth logging, but
#: once per process is enough — not once per request.
_plain_http_prod_warned = False


def _flag(value: str | None) -> bool | None:
    """Parse a boolean env flag; ``None`` when unset or not a boolean."""
    v = str(value or "").strip().lower()
    if v in {"1", "true", "yes", "on"}:
        return True
    if v in {"0", "false", "no", "off"}:
        return False
    return None


def session_cookie_secure(request: Any | None = None) -> bool:
    """The ``Secure`` attribute for the ``certus_session`` cookie.

    Derived from the transport the request ACTUALLY arrived on. A Secure
    cookie served over plain HTTP is dropped by every browser and HTTP
    client, so forcing it from ``CERTUS_ENV`` alone bricked every login on
    prod-env-but-plain-HTTP deployments (stress test 2026-12-20:
    ``CERTUS_ENV=production`` + HTTP staging — register/login returned 2xx
    while every authenticated call 401'd; the session cookie was unusable).
    Over plain HTTP the ``Secure`` attribute protects nothing anyway: the
    transcript is already cleartext.

    Resolution order:

    1. ``CERTUS_COOKIE_SECURE`` explicitly set (``1``/``0``) — operator
       override for exotic proxy shapes. An unparseable value logs a warning
       and is ignored (a typo must never brick login).
    2. The request's actual transport: ``X-Forwarded-Proto: https`` from
       the TLS-terminating proxy, else the request URL scheme. F26 stays
       intact: an HTTPS request always gets ``Secure``, even in dev.
    3. ``CERTUS_ENV`` outside local/dev/test no longer forces the flag —
       it only triggers a once-per-process warning when a request arrives
       over plain HTTP under a production env.
    """
    global _plain_http_prod_warned

    override = _flag(os.environ.get("CERTUS_COOKIE_SECURE"))
    if override is not None:
        return override

    proto = ""
    if request is not None:
        proto = (request.headers.get("x-forwarded-proto") or str(request.url.scheme)).lower()
    if proto in {"https", "wss"}:
        return True

    env = os.environ.get("CERTUS_ENV", "").strip().lower()
    if env not in ("", "local", "dev", "development", "test") and not _plain_http_prod_warned:
        _plain_http_prod_warned = True
        _logger.warning(
            "CERTUS_ENV=%s but a session request arrived over plain HTTP "
            "(proto=%r); issuing the session cookie WITHOUT Secure so "
            "login still works. Terminate TLS in front of the app (the "
            "proxy should send X-Forwarded-Proto: https) or set "
            "CERTUS_COOKIE_SECURE=1 to force Secure regardless.",
            env,
            proto or "unknown",
        )
    return False


def _hash_password(password: str) -> str:
    """argon2id PHC string (never reversible)."""
    return _HASHER.hash(password)


def hash_password(password: str) -> str:
    """Public argon2id hashing hook (invite accept mints credentials)."""
    return _hash_password(password)


def _verify_password(password_hash: str, password: str) -> bool:
    """Constant-time verification of a PHC string against a candidate."""
    try:
        return _HASHER.verify(password_hash, password)
    except Exception:  # noqa: BLE001 - any malformed hash => not verified
        return False


class AuthStore:
    """User registry + session issuer backed by the database.

    One instance per app; every method takes a short-lived session from the
    injected sync ``session_factory`` so requests never share ORM identity.
    """

    def __init__(
        self,
        session_factory: Callable[[], Session],
        *,
        jwt_secret: str | None = None,
    ) -> None:
        self._sf = session_factory
        self._jwt_secret = jwt_secret or ""
        self._lock = threading.Lock()
        #: Opaque fallback tokens (standalone/dev mode without a JWT secret):
        #: ``token -> user_id``. With a secret configured, sessions are
        #: stateless JWTs and this map stays empty.
        self._sessions: dict[str, str] = {}

    # -- persistence ---------------------------------------------------------

    @staticmethod
    def _normalize_email(email: str) -> str:
        return email.strip().lower()

    def _find_by_email(self, session: Session, email: str) -> User | None:
        return session.scalar(select(User).where(User.email == email))

    @staticmethod
    def _public(user: User) -> dict:
        """The wire shape - hashes and org binding never leave the store.

        NOTE: org_id is deliberately NOT in the public shape (test_api_auth
        pins the key set); callers needing the tenant read
        ``org_id_for_token`` instead. ``role`` IS public: org settings like
        the market switch are role-gated in the UI (admin-only).
        """
        return {
            "id": user.id,
            "name": user.full_name or "",
            "email": user.email,
            "role": user.role.value,
        }

    # -- users -----------------------------------------------------------------

    def register(
        self,
        *,
        name: str,
        email: str,
        password: str,
        org_id: Any | None = None,
        market: str | None = None,
    ) -> dict:
        """Create a fresh org + its owner; raises ValueError on duplicates.

        Security invariant (registration isolation): a self-service
        registration NEVER joins an existing tenant unless an explicit
        ``org_id`` is supplied by a trusted caller.

        ``market`` (P1d) seeds the fresh org's procurement market setting
        ("at" | "de"); None/unknown keeps the "at" default.
        """
        from core.organizations import DEFAULT_MARKET, MARKETS

        with self._lock, self._sf() as session:
            email = self._normalize_email(email)
            if self._find_by_email(session, email) is not None:
                raise ValueError("E-Mail-Adresse ist bereits registriert.")
            if org_id is None:
                import uuid as _uuid

                from sqlalchemy import text as _text

                base_slug = f"{name or email.split('@')[0]}".lower()
                slug = _unique_slug(base_slug)
                org = Organization(
                    id=_uuid.uuid4(),
                    name=name or email,
                    slug=slug,
                    market=market if market in MARKETS else DEFAULT_MARKET,
                )
                # Production posture: the API role is a NON-OWNER, so the
                # fresh org's own id must be the tenant GUC for its insert
                # to satisfy the RLS WITH CHECK clause. (SQLite dev/test
                # databases have no set_config and no RLS - skip there.)
                if session.bind is not None and session.bind.dialect.name == "postgresql":
                    session.execute(
                        _text("SELECT set_config('app.tenant_id', :t, true)"),
                        {"t": str(org.id)},
                    )
                session.add(org)
                session.flush()
                org_id = org.id
            elif isinstance(org_id, str):
                # trusted callers may bind an existing org by id (uuid or hex)
                org_id = uuid.UUID(org_id)
            user = User(
                id=new_id("usr"),
                org_id=org_id,
                email=email,
                full_name=name,
                role=UserRole.ADMIN,
                password_hash=_hash_password(password),
                auth_version=0,
            )
            session.add(user)
            session.commit()
            return self._public(user)

    def authenticate(self, *, email: str, password: str) -> dict | None:
        """Verify credentials; returns the public user or None (constant-time).

        Deactivated members (team management) authenticate as None - login
        is refused without leaking whether the account exists.
        """
        with self._lock, self._sf() as session:
            user = self._find_by_email(session, self._normalize_email(email))
            if user is None or not user.password_hash or not user.is_active:
                return None
            if not _verify_password(user.password_hash, password):
                return None
            return self._public(user)

    # -- sessions ---------------------------------------------------------------

    def create_session(self, user_id: str) -> str:
        """Issue a session token: a signed JWT when a secret is configured,
        otherwise an opaque in-memory token (standalone dev mode)."""
        if not self._jwt_secret:
            import secrets as _secrets

            token = _secrets.token_urlsafe(32)
            with self._lock:
                self._sessions[token] = user_id
            return token
        with self._lock, self._sf() as session:
            user = session.get(User, user_id)
            if user is None:
                raise ValueError(f"unknown user {user_id!r}")
            payload = {
                "sub": user.id,
                "org": str(user.org_id),
                "ver": int(user.auth_version),
                # C-4: a stolen token must die with the session it leaked
                # from. 24h hard ceiling on top of auth_version revocation.
                "iat": int(time.time()),
                "exp": int(time.time()) + 86400,
            }
            return jwtlib.encode(payload, self._jwt_secret, algorithm=_ALGORITHM)

    def user_for_token(self, token: str) -> dict | None:
        """Resolve the public user for a token, or None when invalid/revoked."""
        with self._lock:
            opaque_user = self._sessions.get(token)
        if opaque_user is not None or not self._jwt_secret:
            if opaque_user is None:
                return None
            with self._lock, self._sf() as session:
                user = session.get(User, opaque_user)
                return self._public(user) if user is not None and user.is_active else None
        payload = self._decode(token)
        if payload is None:
            return None
        with self._lock, self._sf() as session:
            user = session.get(User, payload.get("sub"))
            if user is None or not user.is_active:
                return None
            if int(payload.get("ver", -1)) != int(user.auth_version):
                return None
            return self._public(user)

    def org_id_for_token(self, token: str) -> str | None:
        """The org_id bound to a session token, without leaking other fields."""
        with self._lock, self._sf() as session:
            user_id = self._sessions.get(token)
            if user_id is not None:
                user = session.get(User, user_id)
                return str(user.org_id) if user is not None else None
        payload = self._decode(token)
        if payload is None:
            return None
        return payload.get("org")

    def delete_session(self, token: str) -> bool:
        """Revoke a token server-side.

        Opaque tokens are dropped from the map; JWTs are revoked by bumping
        the user's ``auth_version`` so previously issued tokens fail the
        version check even though their signature is still valid.
        """
        with self._lock:
            known = self._sessions.pop(token, None)
        payload = self._decode(token) if self._jwt_secret else None
        if known is None and payload is None:
            return False
        subject = known or (payload or {}).get("sub")
        if subject is None:
            return False
        with self._lock, self._sf() as session:
            user = session.get(User, subject)
            if user is None:
                return False
            user.auth_version = int(user.auth_version) + 1
            session.commit()
            return True

    # -- JWT helpers --------------------------------------------------------------

    def _decode(self, token: str) -> dict | None:
        if not token or not self._jwt_secret:
            return None
        try:
            # C-4: require the exp claim - tokens issued before the ceiling
            # existed must re-login instead of living forever.
            payload = jwtlib.decode(
                token,
                self._jwt_secret,
                algorithms=[_ALGORITHM],
                options={"require": ["exp", "sub", "org", "ver"]},
            )
        except Exception:  # noqa: BLE001 - malformed/expired => unauthenticated
            return None
        return payload if isinstance(payload, dict) else None


def _unique_slug(base: str) -> str:
    """A collision-free slug for a fresh organization."""
    cleaned = "".join(c if c.isalnum() or c == "-" else "-" for c in base.lower()).strip("-")
    cleaned = cleaned[:60] or "org"
    return f"{cleaned}-{uuid.uuid4().hex[:8]}"


__all__ = [
    "SESSION_COOKIE",
    "AuthStore",
]
