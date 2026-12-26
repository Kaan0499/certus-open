"""Auth endpoints for the Certus API (standalone router).

Mount with::

    from app.api.routes_auth import create_auth_router
    app.include_router(create_auth_router())

Endpoints (typed to app/web/src/api/types.ts):

    POST /api/v1/auth/register  -> 201 AuthSession + HttpOnly cookie
    POST /api/v1/auth/login     -> 200 AuthSession + HttpOnly cookie
    GET  /api/v1/auth/me        -> 200 AuthSession (401 without cookie)
    POST /api/v1/auth/logout    -> 204, clears the cookie

The session travels as the HttpOnly ``certus_session`` cookie (path="/",
samesite="lax", secure=False for localhost dev) so the same-origin frontend
fetch needs no explicit header. Sessions live in memory only (see
app/api/auth_store.py); users persist to ``<repo>/data/users.json``.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, Response

from .auth_store import AuthStore, session_cookie_secure
from .schemas_auth import AuthLoginRequest, AuthRegisterRequest, AuthSession, AuthUser

SESSION_COOKIE = "certus_session"


def validate_password_or_422(password: str) -> None:
    """H2: length alone is not a policy - complexity + sane max length.

    Shared with the team invite accept flow (routes_team.py): the password
    rules are identical everywhere an account credential is minted.
    """
    import re as _re

    if len(password) > 128:
        raise HTTPException(
            status_code=422,
            detail="Passwort darf höchstens 128 Zeichen lang sein.",
        )
    if len(password) < 8:
        raise HTTPException(
            status_code=422,
            detail="Passwort muss mindestens 8 Zeichen lang sein.",
        )
    if not any(c.isupper() for c in password):
        raise HTTPException(
            status_code=422,
            detail="Passwort muss einen Großbuchstaben enthalten.",
        )
    if not any(c.islower() for c in password):
        raise HTTPException(
            status_code=422,
            detail="Passwort muss einen Kleinbuchstaben enthalten.",
        )
    if not _re.search(r"[0-9]", password):
        raise HTTPException(
            status_code=422,
            detail="Passwort muss eine Ziffer enthalten.",
        )


def create_auth_router(store: AuthStore | None = None) -> APIRouter:
    """Build the auth router with its own AuthStore.

    Args:
        store: the AuthStore to use (database-backed users + argon2id).
            When None a store is built on CERTUS_DATABASE_URL; ``create_app``
            always passes its shared store so every router sees the same
            sessions.
    """
    if store is None:
        from core.persistence.config import session_factory as _sf

        store = AuthStore(_sf())
    router = APIRouter()

    def _set_session_cookie(response: Response, token: str, request: Request | None = None) -> bool:
        """Set-Cookie; ``Secure`` follows the ACTUAL request transport.

        See :func:`app.api.auth_store.session_cookie_secure` — the flag is
        derived from ``X-Forwarded-Proto``/scheme (or the explicit
        ``CERTUS_COOKIE_SECURE`` override), NOT from ``CERTUS_ENV``:
        forcing Secure on a plain-HTTP deployment made every browser drop
        the cookie and bricked login entirely (stress test 2026-12-20).
        Returns whether Secure was applied.
        """
        secure = session_cookie_secure(request)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )
        return secure

    def _clear_session_cookie(response: Response) -> None:
        response.delete_cookie(
            SESSION_COOKIE,
            httponly=True,
            samesite="lax",
            secure=False,
            path="/",
        )

    def _session_user(request: Request) -> dict:
        token = request.cookies.get(SESSION_COOKIE)
        user = store.user_for_token(token) if token else None
        if user is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")
        return user

    @router.post("/api/v1/auth/register", response_model=AuthSession, status_code=201)
    def register(body: AuthRegisterRequest, response: Response, request: Request) -> AuthSession:
        """Create an account and establish a session (201)."""
        validate_password_or_422(body.password)
        # H-3: self-service registration creates its own org; joining an
        # EXISTING org would hand an attacker admin access to a stranger's
        # tenant. Membership is provisioned by the owner, not claimed here.
        # Escape hatch (default OFF) for trusted provisioning environments:
        # CERTUS_ALLOW_ORG_JOIN=1 re-enables the legacy behavior explicitly.
        import os as _os

        join_allowed = _os.environ.get("CERTUS_ALLOW_ORG_JOIN", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        if body.org_id is not None and not join_allowed:
            raise HTTPException(
                status_code=403,
                detail="Selbstregistrierung kann keiner bestehenden Organisation beitreten.",
            )
        try:
            user = store.register(
                name=body.name,
                email=body.email,
                password=body.password,
                org_id=body.org_id,
                market=body.market,
            )
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        token = store.create_session(user["id"])
        _set_session_cookie(response, token, request)
        # Demo mode: provision the fresh tenant with the seeded demo world so
        # the first login lands on a fully-priced tender. Non-blocking failures
        # are logged inside _seed_demo_org; registration itself never fails.
        if getattr(request.app.state, "demo_mode", False):
            seeder = getattr(request.app.state, "demo_seed", None)
            org_id = store.org_id_for_token(token)
            if seeder is not None and org_id is not None:
                seeder(str(org_id))
        return AuthSession(user=AuthUser(**user))

    @router.post("/api/v1/auth/login", response_model=AuthSession)
    def login(body: AuthLoginRequest, response: Response, request: Request) -> AuthSession:
        """Authenticate and establish a session (401 on bad credentials)."""
        user = store.authenticate(email=body.email, password=body.password)
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="E-Mail-Adresse oder Passwort ist falsch.",
            )
        _set_session_cookie(response, store.create_session(user["id"]), request)
        return AuthSession(user=AuthUser(**user))

    @router.get("/api/v1/auth/me", response_model=AuthSession)
    def me(request: Request) -> AuthSession:
        """The current session user; 401 when no valid cookie is present."""
        return AuthSession(user=AuthUser(**_session_user(request)))

    @router.post("/api/v1/auth/logout", status_code=204)
    def logout(request: Request) -> Response:
        """Destroy the session server-side and clear the cookie.

        A fresh Response is built on purpose: FastAPI 0.141 injects a
        ``response`` dependency whose status_code is None, so returning it
        would emit an empty status instead of 204.
        """
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            store.delete_session(token)
        response = Response(status_code=204)
        _clear_session_cookie(response)
        return response

    return router
