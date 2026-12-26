"""Env-gated security hardening for the Certus API surface.

Single canonical security layer (post release-consolidation).

Non-breaking by default: with ``CERTUS_AUTH_TOKEN`` unset or empty the API
behaves exactly as before (anonymous access). Setting ``CERTUS_AUTH_TOKEN``
requires ``Authorization: Bearer <token>`` or ``X-API-Key: <token>`` on every
``/api/v1/*`` request and adds a ``Strict-Transport-Security`` header.

``CERTUS_CORS_ORIGINS`` (comma-separated) opts into a CORS allowlist; unset
means no CORS middleware is registered at all.

Also folds in the WS-P4 security package, one canonical layer:

- ``RateLimitMiddleware`` — sliding-window limiter keyed on client IP,
  registered only when ``RATE_LIMIT_MAX_REQUESTS`` / ``RATE_LIMIT_WINDOW_SECONDS``
  are set (opt-in, like the auth gate; never breaks dev mode).
- Extended security headers — ``Content-Security-Policy``,
  ``Permissions-Policy`` and ``Cross-Origin-Opener-Policy`` are added on top
  of the FIX-C base set.
- ``gdpr_router`` — right-to-erasure endpoint (loud 501 until the WS-P3
  persistence layer is wired; never a silent no-op).
- ``validate_upload`` — size/extension/magic/path-traversal guards for the
  upload endpoint.

CSRF defence-in-depth (Adversarial Review 2026-09 §5.3): the
``CsrfOriginMiddleware`` registered in ``setup_security`` (called by
``create_app``) verifies the Origin
(or Referer fallback) of state-changing requests that carry the
``certus_session`` cookie against the Host origin and the
``CERTUS_CSRF_ALLOWED_ORIGINS`` / ``CERTUS_ALLOWED_ORIGINS`` allowlists.

Cross-origin isolation (Adversarial Review 2026-09 §5.4):
``Cross-Origin-Opener-Policy: same-origin`` is always set.
``Cross-Origin-Embedder-Policy: credentialless`` is OFF by default and
opt-in via ``CERTUS_COEP=1``. COEP requires every embedded cross-origin
subresource to opt in (CORP/CORS + credentials), so enabling it blindly can
break third-party embeds — the Stripe Checkout redirect/portal flow
(app/api/routes_billing.py), Google OAuth popup/redirect flows and any
external imagery. COOP alone already gives the attacker-isolation win
(cross-site documents lose window references) without that breakage risk,
so COEP stays a deliberate operator decision, flipped per deployment once
the embedded resources are known to be COEP-compatible.

All env vars are read at ``create_app()`` time (inside ``setup_security``),
so tests set them BEFORE building the app.
"""

from __future__ import annotations

import os
import secrets
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from .auth_store import SESSION_COOKIE
from .deps import get_current_user

_API_V1_PREFIX = "/api/v1"
_HSTS_VALUE = "max-age=31536000; includeSubDomains"


# ---------------------------------------------------------------------------
# Role enforcement (Phase B2: multi-seat teams)
# ---------------------------------------------------------------------------


#: Role hierarchy: ``admin`` ⊃ ``reviewer`` ⊃ ``estimator``. A level names the
#: MINIMUM role a caller needs; the set lists every UserRole value that
#: satisfies it. ESTIMATOR-only surface does not exist (estimator is the
#: baseline for every authenticated member).
_ROLE_LEVELS: dict[str, frozenset[str]] = {
    "admin": frozenset({"admin"}),
    "reviewer": frozenset({"admin", "reviewer"}),
}

_ROLE_403_DETAIL: dict[str, str] = {
    "admin": "Nur Organisations-Admins dürfen diese Aktion ausführen.",
    "reviewer": "Diese Aktion erfordert die Rolle „Reviewer“ oder „Admin“.",
}


def require_role(level: str) -> Callable:
    """Dependency factory: demand a minimum UserRole from the caller.

    Matrix (docs/ARCHITECTURE_v3.1.md phase B2):

    - ``require_role("admin")``    - team management, org settings, deletion.
    - ``require_role("reviewer")`` - everything operational: price
      confirmation/Freigabe, compliance ack, export, supplier + outreach
      writes.

    Semantics mirror the canonical auth stack: without JWT auth (anonymous
    dev mode) the dependency is a no-op so every existing single-user flow
    keeps working; with JWT auth an anonymous caller is a 401 and an
    authenticated caller below the level is a 403 with a German-ready detail
    (same error convention as the org-deletion endpoint in main.py).
    """
    allowed = _ROLE_LEVELS[level]

    def dep(
        request: Request,
        user: Any | None = Depends(get_current_user),
    ) -> Any | None:
        if user is None:
            if getattr(request.app.state, "jwt_enabled", False):
                raise HTTPException(status_code=401, detail="Nicht angemeldet.")
            return None
        role = getattr(getattr(user, "role", None), "value", None)
        if role not in allowed:
            raise HTTPException(status_code=403, detail=_ROLE_403_DETAIL[level])
        return user

    return dep


# ---------------------------------------------------------------------------
# Auth gate (FIX-C, canonical)
# ---------------------------------------------------------------------------


def _extract_token(
    *,
    authorization: str | None,
    x_api_key: str | None,
) -> str | None:
    """Pull the credential out of ``Authorization: Bearer`` / ``X-API-Key``."""
    if x_api_key and x_api_key.strip():
        return x_api_key.strip()
    if authorization:
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() == "bearer" and token.strip():
            return token.strip()
    return None


def get_api_key(
    authorization: str | None = Header(default=None),
    x_api_key: str | None = Header(default=None),
) -> None:
    """FastAPI dependency: the env-gated bearer/X-API-Key gate.

    With ``CERTUS_AUTH_TOKEN`` unset/empty this is a no-op (dev mode).
    Otherwise the request must carry the token via ``Authorization: Bearer
    <token>`` or ``X-API-Key: <token>``; anything else is a 401.
    """
    expected = os.environ.get("CERTUS_AUTH_TOKEN", "").strip()
    if not expected:
        return
    supplied = _extract_token(authorization=authorization, x_api_key=x_api_key)
    if supplied is None or not secrets.compare_digest(supplied, expected):
        raise HTTPException(status_code=401, detail="missing or invalid API token")


def _api_token() -> str | None:
    token = os.environ.get("CERTUS_AUTH_TOKEN", "").strip()
    return token or None


def _cors_origins() -> list[str] | None:
    raw = os.environ.get("CERTUS_CORS_ORIGINS", "").strip()
    origins = [o.strip() for o in raw.split(",") if o.strip()]
    return origins or None


# ---------------------------------------------------------------------------
# CORS policy (WS-P4 folded in)
# ---------------------------------------------------------------------------

_ALLOWED_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]
_ALLOWED_HEADERS = ["*", "X-Request-ID"]


def cors_origins(env_value: str | None = None) -> list[str]:
    """Parse ``CORS_ORIGINS`` into a list of explicit origins.

    Whitespace around entries is stripped; empty entries are dropped. A
    missing or blank value yields ``[]`` (cross-origin requests blocked).
    """
    raw = env_value if env_value is not None else os.environ.get("CORS_ORIGINS", "")
    return [o.strip() for o in raw.split(",") if o.strip()]


def build_cors_middleware(
    origins: list[str] | None = None,
) -> type[CORSMiddleware]:
    """Build the locked-down CORS middleware *class* for ``add_middleware``.

    Args:
        origins: explicit origin list; defaults to ``cors_origins()`` from
            the environment. Passing ``["*"]`` is refused — credentials plus
            wildcard is never acceptable.
    """
    allow = origins if origins is not None else cors_origins()
    if allow == ["*"]:
        raise ValueError("wildcard CORS with credentials is not allowed")

    class _CertusCORS(CORSMiddleware):
        def __init__(self, app, **kwargs):
            super().__init__(
                app,
                allow_origins=allow,
                allow_credentials=True,
                allow_methods=_ALLOWED_METHODS,
                allow_headers=_ALLOWED_HEADERS,
                expose_headers=["X-Request-ID"],
                max_age=600,
                **kwargs,
            )

    return _CertusCORS


# ---------------------------------------------------------------------------
# Extended security headers (WS-P4 folded in)
# ---------------------------------------------------------------------------


def _extended_headers() -> dict[str, str]:
    """The full Certus header set (WS-P4 + FIX-C base + §5.4 COOP).

    ``Content-Security-Policy``, ``Permissions-Policy`` and
    ``Cross-Origin-Opener-Policy`` are additive hardening; the FIX-C core
    set (nosniff / DENY / referrer / HSTS) is applied by ``setup_security``
    so its semantics (HSTS only in token mode) stay exactly as validated.
    COEP is intentionally NOT here — it is gated behind ``CERTUS_COEP``
    (see the module docstring for the Stripe/OAuth breakage rationale).
    """
    return {
        "Content-Security-Policy": (
            "default-src 'self'; "
            "img-src 'self' data:; "
            "style-src 'self'; "
            "script-src 'self'; "
            "frame-ancestors 'none'; "
            "base-uri 'self'; "
            "form-action 'self'"
        ),
        "Permissions-Policy": ("camera=(), microphone=(), geolocation=(), payment=(), usb=()"),
        "Cross-Origin-Opener-Policy": "same-origin",
    }


def _coep_enabled() -> bool:
    """``CERTUS_COEP=1`` opts into ``Cross-Origin-Embedder-Policy`` (default OFF)."""
    return os.environ.get("CERTUS_COEP", "").strip() == "1"


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Append the full security header set to every response (setdefault)."""

    def _full_header_set(self) -> dict[str, str]:
        base = {
            "Strict-Transport-Security": _HSTS_VALUE,
            "X-Frame-Options": "DENY",
            "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "strict-origin-when-cross-origin",
        }
        if _coep_enabled():
            base["Cross-Origin-Embedder-Policy"] = "credentialless"
        base.update(_extended_headers())
        return base

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        for name, value in self._full_header_set().items():
            response.headers.setdefault(name, value)
        return response


# ---------------------------------------------------------------------------
# Rate limiting (WS-P4 folded in)
# ---------------------------------------------------------------------------

#: Upper bound on distinct tracked client keys. Past this, idle keys are
#: evicted on demand (oldest first by last-seen), keeping memory bounded.
MAX_TRACKED_KEYS = 10_000


class RateLimitMiddleware(BaseHTTPMiddleware):
    """Sliding-window limiter keyed on client identity (opt-in).

    Registered by ``setup_security`` only when ``RATE_LIMIT_MAX_REQUESTS``
    and/or ``RATE_LIMIT_WINDOW_SECONDS`` are set; otherwise absent entirely
    (dev mode stays unchanged). Returns typed 429 JSON + ``Retry-After``.
    """

    def __init__(
        self,
        app: Callable,
        *,
        max_requests: int | None = None,
        window_seconds: int | None = None,
        trust_forwarded_for: bool | None = None,
        trusted_proxies: set[str] | None = None,
    ) -> None:
        super().__init__(app)
        self.max_requests = max_requests or int(os.environ.get("RATE_LIMIT_MAX_REQUESTS", "100"))
        self.window_seconds = window_seconds or int(
            os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "60")
        )
        # Credential endpoints get their own, far tighter budget: brute force
        # must hit a wall long before the global bucket matters.
        self.auth_max_requests = int(os.environ.get("AUTH_RATE_LIMIT_MAX", "10"))
        self.auth_window_seconds = int(os.environ.get("AUTH_RATE_LIMIT_WINDOW_SECONDS", "60"))
        self._auth_hits: dict[str, deque[float]] = defaultdict(deque)
        # F18 (security-testing 2026-09-20): X-Forwarded-For is NEVER trusted
        # by default - a client can forge it to rotate past every bucket. It
        # is honored only when the operator explicitly opted in
        # (CERTUS_TRUST_FORWARDED_FOR=1) AND the direct peer is one of the
        # listed trusted proxies (CERTUS_TRUSTED_PROXY_IPS, comma-separated).
        if trust_forwarded_for is None:
            trust_forwarded_for = os.environ.get("CERTUS_TRUST_FORWARDED_FOR", "").strip() == "1"
        self.trust_forwarded_for = trust_forwarded_for
        if trusted_proxies is None:
            raw = os.environ.get("CERTUS_TRUSTED_PROXY_IPS", "").strip()
            trusted_proxies = {p.strip() for p in raw.split(",") if p.strip()}
        self.trusted_proxies = trusted_proxies
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._last_seen: dict[str, float] = {}
        if self.max_requests < 1 or self.window_seconds < 1:
            raise ValueError("rate-limit budget and window must be >= 1")

    def _client_key(self, request: Request) -> str:
        peer = request.client.host if request.client else "unknown"
        if self.trust_forwarded_for and peer in self.trusted_proxies:
            fwd = request.headers.get("x-forwarded-for")
            if fwd:
                first = fwd.split(",")[0].strip()
                if first:
                    return first
        return peer

    def _prune(self, key: str, now: float) -> None:
        window_start = now - self.window_seconds
        hits = self._hits[key]
        while hits and hits[0] <= window_start:
            hits.popleft()

    def _evict_if_needed(self, now: float) -> None:
        """Keep the tracked-key map bounded by dropping long-idle keys."""
        if len(self._hits) <= MAX_TRACKED_KEYS:
            return
        idle = [
            k
            for k, hits in self._hits.items()
            if not hits or now - self._last_seen.get(k, 0.0) > self.window_seconds
        ]
        for k in idle[: MAX_TRACKED_KEYS // 2]:
            self._hits.pop(k, None)
            self._last_seen.pop(k, None)

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        now = time_monotonic()
        key = self._client_key(request)
        self._evict_if_needed(now)
        self._prune(key, now)

        # Tighter auth bucket first: register/login/logout are exactly where a
        # credential attack lives.
        if request.url.path.startswith("/api/v1/auth/"):
            hits = self._auth_hits[key]
            while hits and hits[0] <= now - self.auth_window_seconds:
                hits.popleft()
            if len(hits) >= self.auth_max_requests:
                retry_after = max(1, int(self.auth_window_seconds - (now - hits[0])))
                return JSONResponse(
                    status_code=429,
                    content={
                        "error": "rate_limit_exceeded",
                        "detail": (
                            f"too many auth attempts (limit "
                            f"{self.auth_max_requests} per "
                            f"{self.auth_window_seconds}s); retry after "
                            f"{retry_after}s"
                        ),
                        "request_id": getattr(request.state, "correlation_id", None),
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            hits.append(now)

        if len(self._hits[key]) >= self.max_requests:
            retry_after = max(1, int(self.window_seconds - (now - self._hits[key][0])))
            return JSONResponse(
                status_code=429,
                content={
                    "error": "rate_limit_exceeded",
                    "detail": (
                        f"too many requests (limit {self.max_requests} per "
                        f"{self.window_seconds}s); retry after {retry_after}s"
                    ),
                    "request_id": request.state.correlation_id
                    if hasattr(request.state, "correlation_id")
                    else None,
                },
                headers={"Retry-After": str(retry_after)},
            )
        self._hits[key].append(now)
        self._last_seen[key] = now
        return await call_next(request)


def _rate_limit_env_configured() -> bool:
    return bool(
        os.environ.get("RATE_LIMIT_MAX_REQUESTS", "").strip()
        or os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "").strip()
    )


# ---------------------------------------------------------------------------
# CSRF Origin/Referer check (Superform Wave 1)
# ---------------------------------------------------------------------------

#: Methods that can change server state; every other method (GET, HEAD,
#: OPTIONS, TRACE) is CSRF-safe and always passes.
_CSRF_STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _origin_of(url: str) -> str | None:
    """Normalize an Origin/Referer URL to its ``scheme://host`` origin.

    Returns ``None`` when the value has no scheme or host (a Referer may be
    stripped to a bare path by privacy tooling) - such values carry no
    origin claim and are treated as "absent".
    """
    parts = urlsplit(url)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


class CsrfOriginMiddleware(BaseHTTPMiddleware):
    """Reject state-changing cross-origin cookie requests (Origin/Referer).

    Trust model (Adversarial Review 2026-09 §5.3): the ``certus_session``
    cookie travels automatically on every request a browser makes -
    including forged cross-site ones. The browser, not the attacker, sets
    ``Origin`` (and ``Referer``), and both are forbidden header names an
    attacker cannot forge, so comparing their origin against the request's
    own Host origin is a reliable CSRF defence on top of ``SameSite=Lax``.

    The check applies ONLY to browser-originated cookie requests:

    - Enforcement requires the ``certus_session`` cookie AND no
      ``Authorization`` header. Bearer-token callers are exempt - bearer
      credentials are not ambient, a cross-site request cannot attach them,
      so there is no CSRF risk and an Origin misconfiguration must never
      lock out API clients. A request with neither cookie nor Authorization
      header carries nothing forgeable and flows to the normal auth chain
      (401 there) instead of a misleading 403.
    - ``Origin`` present (else ``Referer`` as fallback): its ``scheme://host``
      must equal ``{request.url.scheme}://{Host}`` or be listed in the
      allowlist (``CERTUS_CSRF_ALLOWED_ORIGINS`` and/or
      ``CERTUS_ALLOWED_ORIGINS``, comma-separated, unioned; the built-in dev
      origins ``http://localhost:5173`` / ``http://127.0.0.1:5173`` - the
      Vite dev server calling the API cross-port - are always allowed);
      otherwise 403.
    - Both headers absent: ALLOW - non-browser API clients (curl, CI,
      service-to-service) are immune to CSRF, and this keeps the API
      contract unchanged for every existing TestClient integration test
      (they send neither).

    Scheme+host is compared consistently on both sides, so a proxy deployment
    where Host is ``localhost:8000`` and Origin is ``http://localhost:8000``
    still matches.
    """

    #: Vite dev server origin: the UI on :5173 calls the API on :8000, so its
    #: Origin can never equal the Host origin. Always trusted by default.
    _DEFAULT_DEV_ORIGINS: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )

    def __init__(self, app: Callable, *, allowed_origins: list[str] | None = None) -> None:
        super().__init__(app)
        if allowed_origins is not None:
            self.allowed_origins = list(allowed_origins)
        else:
            # Env read at construction time, like every other env var in this
            # module: tests set it BEFORE building the app. Both variable
            # names are honored (union) - ``CERTUS_CSRF_ALLOWED_ORIGINS`` is
            # the canonical CSRF list, ``CERTUS_ALLOWED_ORIGINS`` the generic
            # alias for deployment configs that name it per its purpose.
            raw = (
                os.environ.get("CERTUS_CSRF_ALLOWED_ORIGINS", "")
                + ","
                + os.environ.get("CERTUS_ALLOWED_ORIGINS", "")
            )
            self.allowed_origins = [o.strip() for o in raw.split(",") if o.strip()]
            self.allowed_origins.extend(self._DEFAULT_DEV_ORIGINS)

    def _host_origin(self, request: Request) -> str:
        host = request.headers.get("host", "").lower()
        return f"{request.url.scheme}://{host}"

    def _is_trusted(self, origin: str, request: Request) -> bool:
        return origin == self._host_origin(request) or origin in self.allowed_origins

    def _applies(self, request: Request) -> bool:
        """Whether THIS request is in scope of the Origin check.

        Bearer-auth requests are exempt (no ambient-credential CSRF risk);
        no cookie and no Authorization header -> nothing forgeable, let the
        request reach normal auth handling (401 later).
        """
        if request.headers.get("authorization"):
            return False
        return SESSION_COOKIE in request.cookies

    async def dispatch(self, request: Request, call_next: Callable) -> Response:
        if request.method in _CSRF_STATE_CHANGING and self._applies(request):
            header_url = request.headers.get("origin") or request.headers.get("referer")
            origin = _origin_of(header_url) if header_url else None
            if origin is not None and not self._is_trusted(origin, request):
                return JSONResponse(
                    status_code=403,
                    content={
                        "error": "csrf_origin_rejected",
                        "detail": "cross-origin state-changing request rejected (CSRF)",
                        "origin": origin,
                        "expected_origin": self._host_origin(request),
                        "allowed_origins": self.allowed_origins,
                    },
                )
        return await call_next(request)


# ---------------------------------------------------------------------------
# GDPR right-to-erasure surface (WS-P4 folded in)
# ---------------------------------------------------------------------------


class DeletionRequest(BaseModel):
    """Body of a GDPR erasure request."""

    tenant_id: str
    reason: str | None = None
    confirmed: bool = True


class DeletionResult(BaseModel):
    """Acknowledged deletion (or a loud 501 before WS-P3 lands)."""

    status: str = "deleted"
    tenant_id: str
    deleted_entities: int = 0


gdpr_router = APIRouter(tags=["gdpr"])


def _delete_tenant_data(org_id: str) -> dict:
    """Run the real org wipe through the surviving persistence layer.

    Deleting the ``organizations`` row cascades (``ON DELETE CASCADE``) to
    every org-scoped child table in one statement.
    """
    import uuid as _uuid

    from sqlalchemy import delete as sa_delete

    from core.persistence.config import session_factory as _session_factory
    from db.models import Organization

    try:
        org_uuid = _uuid.UUID(str(org_id))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="org id must be a UUID") from exc

    session = _session_factory()()
    try:
        result = session.execute(sa_delete(Organization).where(Organization.id == org_uuid))
        deleted = bool(result.rowcount)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
    if not deleted:
        raise HTTPException(status_code=404, detail=f"organisation {org_id!r} nicht gefunden")
    return {"deleted_entities": 1 if deleted else 0}


def _require_tenant_deletion_authorization(request: Request, tenant_id: str) -> None:
    """C-1: erasure is never an anonymous operation - in ANY auth mode.

    JWT deployments: the caller must be authenticated, act inside the target
    org, and hold the owner role - cross-org mass deletion by any other
    tenant (or by an anonymous caller) is a 401/403.

    Legacy (non-JWT) deployments: FAIL CLOSED with a 403. There is no
    per-tenant identity to authorize against when only the shared
    ``CERTUS_AUTH_TOKEN`` gate is configured, so right-to-erasure is refused
    until the deployment runs JWT operator mode (F19, security-testing
    2026-09-20 - a static-token holder previously reached the cascade
    ``DELETE`` for ARBITRARY tenant ids).
    """
    import jwt as _jwt

    from db.models import User

    if not getattr(request.app.state, "jwt_enabled", False):
        raise HTTPException(
            status_code=403,
            detail=(
                "Tenant-Deletion erfordert den JWT-Operator-Modus "
                "(CERTUS_JWT_SECRET); ohne Identitätsbindung verweigert."
            ),
        )
    token = request.cookies.get("certus_session")
    if not token:
        authorization = request.headers.get("Authorization")
        if authorization:
            scheme, _, value = authorization.partition(" ")
            if scheme.lower() == "bearer":
                token = value.strip()
    if not token:
        raise HTTPException(status_code=401, detail="Nicht angemeldet.")
    try:
        payload = _jwt.decode(token, request.app.state.jwt_secret, algorithms=["HS256"])
    except Exception:  # noqa: BLE001 - malformed/expired token => 401
        raise HTTPException(status_code=401, detail="Nicht angemeldet.") from None
    if str(payload.get("org", "")) != str(tenant_id).strip():
        raise HTTPException(
            status_code=403,
            detail=f"Zugriff auf Organisation {tenant_id} verweigert.",
        )
    session_factory = getattr(request.app.state, "session_factory", None)
    if session_factory is None:
        return
    with session_factory() as session:
        user = session.get(User, payload.get("sub"))
        if user is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        role = getattr(getattr(user, "role", None), "value", None)
    if role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Nur Owner dürfen ihre Organisation löschen.",
        )


@gdpr_router.post("/api/v1/tenant/data:deletion", response_model=DeletionResult)
def request_tenant_deletion(
    body: DeletionRequest,
    request: Request,
) -> DeletionResult:
    """Right-to-erasure: delete every record scoped to the given organisation.

    Executes the FK cascade synchronously and returns the number of deleted
    entities.
    """
    if not body.confirmed:
        raise HTTPException(status_code=400, detail="deletion must be confirmed")
    if not body.tenant_id.strip():
        raise HTTPException(status_code=400, detail="tenant_id is required")
    _require_tenant_deletion_authorization(request, body.tenant_id)
    result = _delete_tenant_data(body.tenant_id)
    return DeletionResult(
        tenant_id=body.tenant_id,
        deleted_entities=int(result.get("deleted_entities", 0)),
    )


# ---------------------------------------------------------------------------
# Upload validation (WS-P4 folded in)
# ---------------------------------------------------------------------------


class UploadValidationError(Exception):
    """Base error for a rejected upload."""


class UploadTooLargeError(UploadValidationError):
    """Payload exceeds ``UPLOAD_MAX_SIZE_MB``."""


class UploadTypeNotAllowedError(UploadValidationError):
    """Extension is not in the allow-list."""


class UploadMagicMismatchError(UploadValidationError):
    """Extension says one type, magic bytes say another."""


class UploadPathTraversalError(UploadValidationError):
    """Filename contains directory traversal or an absolute path."""


ALLOWED_EXTENSIONS: frozenset[str] = frozenset({".onlv", ".zip"})
"""Tender files are `.onlv`; supplier reply bundles arrive as `.zip`."""

_ZIP_MAGICS: tuple[bytes, ...] = (b"PK\x03\x04", b"PK\x05\x06")
_MAGIC_SNIFF_BYTES = 16


@dataclass(frozen=True)
class ValidatedUpload:
    """Result of a successful validation."""

    safe_filename: str
    is_zip: bool
    size_bytes: int


def validate_upload(
    *,
    filename: str,
    content: bytes,
    max_size_mb: int | None = None,
) -> ValidatedUpload:
    """Validate one upload; raises a typed ``UploadValidationError``."""
    limit_mb = (
        max_size_mb if max_size_mb is not None else int(os.environ.get("UPLOAD_MAX_SIZE_MB", "30"))
    )
    limit_bytes = limit_mb * 1024 * 1024

    if len(content) > limit_bytes:
        raise UploadTooLargeError(f"upload of {len(content)} bytes exceeds the {limit_mb} MB limit")

    safe = _sanitise_filename(filename)
    ext = os.path.splitext(safe)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UploadTypeNotAllowedError(
            f"extension {ext!r} is not allowed; expected one of {sorted(ALLOWED_EXTENSIONS)}"
        )

    sniff = content[:_MAGIC_SNIFF_BYTES]
    if ext == ".zip":
        if not sniff.startswith(_ZIP_MAGICS):
            raise UploadMagicMismatchError(
                "file claims .zip but does not start with a ZIP local-file header"
            )
        return ValidatedUpload(safe_filename=safe, is_zip=True, size_bytes=len(content))

    stripped = sniff.lstrip(b"\xef\xbb\xbf \t\r\n")
    if not stripped.startswith(b"<"):
        raise UploadMagicMismatchError("file claims .onlv but does not look like XML")
    return ValidatedUpload(safe_filename=safe, is_zip=False, size_bytes=len(content))


def _sanitise_filename(filename: str) -> str:
    """Return the basename only; raise on traversal or absolute paths."""
    if "\x00" in filename:
        raise UploadPathTraversalError("filename contains a NUL byte")
    norm = filename.replace("\\", "/")
    if norm.startswith("/"):
        raise UploadPathTraversalError("absolute paths are not allowed")
    if len(norm) >= 2 and norm[0].isalpha() and norm[1] == ":":
        raise UploadPathTraversalError("absolute paths are not allowed")
    if ".." in norm.split("/"):
        raise UploadPathTraversalError("path traversal (..) is not allowed")
    base = norm.rsplit("/", 1)[-1]
    if not base or base in {".", ".."}:
        raise UploadPathTraversalError("filename must not be empty or a dot-path")
    return base


# ---------------------------------------------------------------------------
# One-call wiring (canonical)
# ---------------------------------------------------------------------------


def setup_security(app: FastAPI) -> None:
    """Wire the single canonical security stack (all opt-in / env-gated).

    1. Auth gate middleware — only when ``CERTUS_AUTH_TOKEN`` is set.
    2. CORS allowlist — only when ``CERTUS_CORS_ORIGINS`` is set.
    3. Security headers — always (core FIX-C set + extended CSP/PP/COOP;
       COEP only when ``CERTUS_COEP=1``).
    4. Rate limiting — only when ``RATE_LIMIT_*`` env vars are set.
    5. GDPR right-to-erasure router — always (loud 501 until WS-P3).
    """
    token = _api_token()
    origins = _cors_origins()

    # M4: Strict-Transport-Security is set whenever any authentication is in
    # play - the legacy shared token OR the JWT layer (CERTUS_JWT_SECRET). In a
    # JWT-only production deployment the cookie must still be HTTPS-only.
    _env = os.environ.get("CERTUS_ENV", "").strip().lower()
    _secure_env = _env not in ("", "local", "dev", "development", "test")
    _hsts = (
        token is not None or bool(os.environ.get("CERTUS_JWT_SECRET", "").strip()) or _secure_env
    )

    if token is not None:
        expected = token

        @app.middleware("http")
        async def _auth_gate(request: Request, call_next):
            if request.url.path.startswith(_API_V1_PREFIX):
                supplied = _extract_token(
                    authorization=request.headers.get("Authorization"),
                    x_api_key=request.headers.get("X-API-Key"),
                )
                if supplied is None or not secrets.compare_digest(supplied, expected):
                    return JSONResponse(
                        status_code=401,
                        content={"detail": "missing or invalid API token"},
                    )
            return await call_next(request)

    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    # §5.3 CSRF defence-in-depth: always registered. The middleware itself
    # self-gates - it only 403s browser-originated state-changing requests
    # that carry the session cookie AND a mismatched Origin/Referer, so
    # non-browser clients (curl/CI/bearer callers) and same-origin requests
    # are unaffected by construction.
    app.add_middleware(CsrfOriginMiddleware)

    # §5.4: COEP is opt-in (CERTUS_COEP=1) so Stripe Checkout redirects and
    # Google OAuth embeds keep working by default; COOP flows through
    # _extended_headers() and is always on.
    coep_enabled = _coep_enabled()

    @app.middleware("http")
    async def _security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        # F25 (security-testing 2026-09-20): same-origin resource isolation
        # + no-store for the API surface. COEP stays operator opt-in
        # (CERTUS_COEP=1) - it breaks Stripe/OAuth embeds when flipped blind.
        response.headers.setdefault("Cross-Origin-Resource-Policy", "same-origin")
        response.headers.setdefault("Cache-Control", "no-store")
        if coep_enabled:
            response.headers["Cross-Origin-Embedder-Policy"] = "credentialless"
        if _hsts:
            response.headers["Strict-Transport-Security"] = _HSTS_VALUE
        for name, value in _extended_headers().items():
            response.headers.setdefault(name, value)
        return response

    if _rate_limit_env_configured():
        app.add_middleware(RateLimitMiddleware)

    app.include_router(gdpr_router)


# ---------------------------------------------------------------------------
# Helpers used by tests
# ---------------------------------------------------------------------------


def time_monotonic() -> float:
    """Testable clock indirection for the rate limiter."""
    import time

    return time.monotonic()
