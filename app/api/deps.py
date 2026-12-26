"""Request-scoped FastAPI dependencies: DB session + auth context.

WS-1 provided a header/dev tenant stub; WS-2 upgrades resolution to the
authenticated user's tenant. ``get_current_user`` is env-gated and
non-breaking: with JWT auth not enabled (no ``CERTUS_JWT_SECRET``), it returns
``None`` so the API stays anonymous (the existing dev mode). When enabled, a
valid ``certus_session`` cookie or ``Authorization: Bearer <jwt>`` resolves the
acting ``User`` (and thus their tenant); an invalid token is a 401.

B4: the anonymous dev stub (``X-Tenant-Id``/``X-Org-Id`` header) is fail-safe
opt-in — it is honored only when ``CERTUS_ALLOW_HEADER_TENANT=1`` is set
(dev/standalone only; never enable with real auth). Unset, the header is
ignored and anonymous requests resolve the app's default tenant.

M1 (machine-to-machine): a request whose credential is a ``certus_``-prefixed
API key (``Authorization: Bearer certus_...`` or ``X-API-Key: certus_...``)
authenticates WITHOUT a browser session. This is the single auth seam: it
hooks into ``get_current_user`` BEFORE JWT/session parsing, so every
downstream consumer (``require_role``, ``auth_guard``, ``get_tenant_id``,
RLS scoping) works unchanged. The key resolves to an ``ApiKeyPrincipal``
bound to the key's org: scope ``read`` acts as estimator (read-only),
``read_write`` as reviewer (operational writes) - admin surfaces stay
human-only by design. An explicit ``certus_`` credential that does not
resolve is ALWAYS a 401 (never a silent downgrade to anonymous). Session
JWT and the static ``CERTUS_AUTH_TOKEN`` gate keep working unchanged.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy import text
from sqlalchemy.orm import Session

from db.models import User
from db.models.enums import UserRole

from .auth_store import SESSION_COOKIE

__all__ = ["ApiKeyPrincipal", "auth_guard", "get_current_user", "get_session", "get_tenant_id"]

#: Every machine credential starts with this prefix (core.api_keys).
_API_KEY_PREFIX = "certus_"

#: Methods that change server state; only these leave a machine audit row.
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


@dataclass(frozen=True)
class ApiKeyPrincipal:
    """Request identity of a per-tenant API key (M1 machine-to-machine).

    Duck-types the two fields the auth stack reads from ``User``:
    ``org_id`` (tenant resolution + RLS scoping) and ``role`` (the UserRole
    enum, so ``require_role`` works unchanged). Scope mapping:
    ``read`` -> estimator (read-only), ``read_write`` -> reviewer
    (operational writes). ``require_role("admin")`` can NEVER be satisfied
    by a key - key/team/org management stays human.
    """

    org_id: str
    key_id: str
    key_prefix: str
    scope: str

    @property
    def role(self) -> UserRole:
        """The machine principal's role, derived from the key scope."""
        return UserRole.REVIEWER if self.scope == "read_write" else UserRole.ESTIMATOR


def get_session(request: Request) -> Iterator[Session]:
    """Yield a DB session scoped to the request, committing on success.

    Reads ``app.state.session_factory``, set at ``create_app`` time. Any
    exception rolls back the whole request (no partial pipeline/ledger state).
    """
    session = request.app.state.session_factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _request_token(request: Request) -> str | None:
    """The JWT from the ``certus_session`` cookie or ``Authorization: Bearer``.

    Supporting both keeps the browser (cookie) and API/OAuth clients (header)
    on the same stateless token.
    """
    token = request.cookies.get(SESSION_COOKIE)
    if token and token.strip():
        return token.strip()
    authorization = request.headers.get("Authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip():
            return value.strip()
    return None


def _request_api_key(request: Request) -> str | None:
    """The M1 API key from ``X-API-Key`` or ``Authorization: Bearer``.

    ONLY ``certus_``-prefixed credentials are API keys; anything else keeps
    the existing JWT/static-token handling unchanged. X-API-Key wins over
    Bearer (same precedence as the static-token gate in security.py).
    """
    x_api_key = request.headers.get("X-API-Key")
    if x_api_key and x_api_key.strip().startswith(_API_KEY_PREFIX):
        return x_api_key.strip()
    authorization = request.headers.get("Authorization")
    if authorization:
        scheme, _, value = authorization.partition(" ")
        if scheme.lower() == "bearer" and value.strip().startswith(_API_KEY_PREFIX):
            return value.strip()
    return None


def _api_key_principal(request: Request, raw_key: str) -> ApiKeyPrincipal | None:
    """Resolve the key material to a live principal (or None).

    The lookup runs on the PRIVILEGED auth session factory (like AuthStore):
    at credential-resolution time the tenant GUC is not yet set, so an
    RLS-guarded request session would never see the row (production
    non-owner posture). ``last_used_at`` commits immediately here - a
    separate micro-transaction from the request's own session.
    """
    from core.api_keys import find_key

    factory = getattr(request.app.state, "auth_session_factory", None) or getattr(
        request.app.state, "session_factory", None
    )
    if factory is None:
        return None
    with factory() as session:
        row = find_key(session, raw_key)
        if row is None:
            return None
        session.commit()
        return ApiKeyPrincipal(
            org_id=str(row.org_id),
            key_id=str(row.id),
            key_prefix=row.key_prefix,
            scope=str(row.scope),
        )


def get_current_user(
    request: Request,
    session: Session = Depends(get_session),
) -> User | None:
    """Resolve the authenticated user, or ``None`` when auth is disabled/anonymous.

    When ``CERTUS_JWT_SECRET``/``jwt_secret`` is set (``app.state.jwt_enabled``)
    a present-but-invalid token is a 401. When `require_auth` is on, even an
    absent token is a 401. Otherwise (dev/standalone) returns ``None``.

    M1: a ``certus_``-prefixed credential (Bearer or X-API-Key) is an API
    key, never a session JWT - it resolves to an ``ApiKeyPrincipal`` first.
    An explicit key credential that fails resolution is a 401 in EVERY mode
    (an invalid credential must never downgrade to anonymous).
    """
    raw_key = _request_api_key(request)
    if raw_key is not None:
        principal = _api_key_principal(request, raw_key)
        if principal is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        return principal  # type: ignore[return-value]
    if not getattr(request.app.state, "jwt_enabled", False):
        return None
    token = _request_token(request)
    if not token:
        if getattr(request.app.state, "require_auth", False):
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        return None
    try:
        payload = jwt.decode(
            token,
            request.app.state.jwt_secret,
            algorithms=["HS256"],
            options={"require": ["exp", "sub", "org", "ver"]},
        )
    except Exception:  # noqa: BLE001 - any malformed/expired token => 401
        raise HTTPException(status_code=401, detail="Nicht angemeldet.") from None
    user = session.get(User, payload.get("sub"))
    if user is None or not user.is_active:
        # Deactivated team members (B2) are rejected like unknown users.
        raise HTTPException(status_code=401, detail="Nicht angemeldet.")
    # M2: reject tokens whose session-version no longer matches (logged out /
    # revoked). A stolen pre-logout token cannot be replayed after logout.
    if int(payload.get("ver", 0)) != user.auth_version:
        raise HTTPException(status_code=401, detail="Nicht angemeldet.")
    return user


def auth_guard(
    request: Request,
    user: User | None = Depends(get_current_user),
) -> User | None:
    """Demand identity on state-changing endpoints whenever JWT auth is on.

    Rule (H2/C1): once a ``jwt_secret`` is configured, an anonymous caller is
    a 401 on mutating/audit-sensitive endpoints REGARDLESS of the lax
    ``require_auth=False`` setting. Without JWT auth (dev mode) everything
    stays anonymous, exactly as before.
    """
    if user is None and getattr(request.app.state, "jwt_enabled", False):
        raise HTTPException(status_code=401, detail="Nicht angemeldet.")
    return user


def get_tenant_id(
    request: Request,
    user: User | None = Depends(get_current_user),
    session: Session = Depends(get_session),
) -> Iterator[str]:
    """Resolve the acting tenant and scope the request's DB session to it.

    Order: authenticated user's tenant (WS-2) -> ``X-Tenant-Id`` header
    (ONLY with ``CERTUS_ALLOW_HEADER_TENANT=1``, dev/standalone opt-in) ->
    the app's default tenant.

    On resolution the request session's transaction is scoped so Postgres
    Row-Level Security (``app.tenant_id`` GUC, WS-3) admits only that
    tenant's rows. ``set_config(..., true)`` makes it transaction-local, so it
    resets on commit/rollback and never leaks to the pooled connection.
    """
    tid = _resolve_tenant(request, user)
    session.execute(text("SELECT set_config('app.tenant_id', :tid, true)"), {"tid": tid})
    if isinstance(user, ApiKeyPrincipal) and request.method in _MUTATING_METHODS:
        _audit_api_key_mutation(session, user, request)
    yield tid


def _audit_api_key_mutation(session: Session, principal: ApiKeyPrincipal, request: Request) -> None:
    """M1: successful mutating API-key requests leave an audit row.

    Reuses the canonical audit stream (``audit_log`` via the AuditLog model,
    exactly what ``_append_audit`` in main.py appends). The row joins the
    request's transaction: it commits only when the mutation commits and
    rolls back with any failure - only SUCCESSFUL mutations persist an
    entry. Runs after ``set_config`` so the RLS WITH CHECK admits it.
    """
    from db.models import AuditLog
    from db.models.enums import AuditEvent, AuditRole

    session.add(
        AuditLog(
            org_id=uuid.UUID(principal.org_id),
            task_id=f"api-key:{principal.key_prefix}"[:64],
            agent_id=f"api-key:{principal.key_prefix}"[:200],
            model="certus-api",
            role=AuditRole.INTEGRATOR,
            event=AuditEvent.PROGRESS,
            summary=f"API-Key Mutation {request.method} {request.url.path}",
        )
    )
    session.flush()


def _header_tenant_opt_in() -> bool:
    """B4 fail-safe: the ``X-Tenant-Id`` dev stub is explicit opt-in.

    The header is honored ONLY when ``CERTUS_ALLOW_HEADER_TENANT=1`` (exact
    value; dev/standalone only - never enable with real auth). Default
    (unset/any other value) is fail-safe: the header is ignored and
    unauthenticated requests resolve the app's default tenant, exactly as
    before the header existed. Read per request so tests can monkeypatch it.
    """
    return os.environ.get("CERTUS_ALLOW_HEADER_TENANT", "").strip() == "1"


def _resolve_tenant(request: Request, user: User | None) -> str:
    if user is not None:
        # The acting org ALWAYS comes from the authenticated user's membership.
        return str(user.org_id)
    # The X-Tenant-Id header is a dev/standalone stub and is only trusted when
    # authentication is not configured at all AND the operator explicitly opted
    # in via CERTUS_ALLOW_HEADER_TENANT=1 (fail-safe default: ignored). Once
    # JWT auth is enabled (production), the acting tenant ALWAYS comes from the
    # authenticated user's membership - never from a client-supplied header,
    # so an anonymous caller cannot select another tenant. F20 (security-
    # testing 2026-09-20): a legacy shared-token deployment (CERTUS_AUTH_TOKEN
    # set, no JWT) must also NEVER honor a client-chosen tenant - every
    # credential holder behind the shared token would otherwise switch into
    # any org and read its data.
    if (
        not getattr(request.app.state, "jwt_enabled", False)
        and _header_tenant_opt_in()
        and not os.environ.get("CERTUS_AUTH_TOKEN", "").strip()
    ):
        tenant = request.headers.get("X-Org-Id") or request.headers.get("X-Tenant-Id")
        if tenant and tenant.strip():
            return tenant.strip()
    return str(request.app.state.default_org_id)
