"""Superform Wave 1: CSRF Origin/Referer middleware tests.

Builds a throwaway FastAPI app with only the CSRF middleware (never touches
app/api/main.py, needs no database — the shared Postgres test DB stays
untouched) and proves the cookie-gated trust model (Adversarial Review
2026-09 §5.3 — the check applies to browser-originated cookie requests only):

- a state-changing request WITH the certus_session cookie and a foreign
  Origin is 403
- a same-origin state-changing cookie request passes through (any non-403
  status proves the CSRF layer handed the request to the route)
- safe methods (GET) are exempt even with a foreign Origin + cookie
- neither Origin nor Referer -> allowed (non-browser clients are immune)
- no cookie and no Authorization header -> allowed (flows to normal auth
  handling; 401 later, never a CSRF 403)
- Referer fallback: foreign Referer with no Origin -> 403
- CERTUS_CSRF_ALLOWED_ORIGINS allowlist: a listed foreign Origin passes
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.security import CsrfOriginMiddleware

#: The HttpOnly session cookie the auth layer sets; its PRESENCE is what
#: brings a request into scope of the Origin check.
_SESSION_COOKIE = {"certus_session": "browser-session-token"}


def _csrf_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(CsrfOriginMiddleware)

    @app.post("/submit")
    def submit() -> dict:
        return {"ok": True}

    @app.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    return app


def _browser() -> TestClient:
    """A logged-in browser: the session cookie rides on every request."""
    return TestClient(_csrf_app(), cookies=_SESSION_COOKIE)


def _anon() -> TestClient:
    """No cookies at all (curl / service-to-server)."""
    return TestClient(_csrf_app())


# ---------------------------------------------------------------------------
# Origin check
# ---------------------------------------------------------------------------


def test_post_with_cookie_and_foreign_origin_rejected() -> None:
    client = _browser()
    response = client.post("/submit", headers={"Origin": "https://evil.example"})
    assert response.status_code == 403
    assert response.json()["error"] == "csrf_origin_rejected"


def test_post_with_cookie_and_same_origin_allowed() -> None:
    # TestClient base URL is http://testserver -> its Host origin matches.
    client = _browser()
    response = client.post("/submit", headers={"Origin": "http://testserver"})
    assert response.status_code == 200


def test_get_with_cookie_and_foreign_origin_allowed() -> None:
    """Safe methods are exempt: a cross-site GET cannot change state."""
    client = _browser()
    response = client.get("/ping", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200


def test_post_with_cookie_without_origin_and_referer_allowed() -> None:
    """Non-browser clients send neither header - CSRF does not apply."""
    client = _browser()
    response = client.post("/submit")
    assert response.status_code == 200


def test_post_without_cookie_and_foreign_origin_flows_through() -> None:
    """No cookie AND no Authorization header -> nothing forgeable to abuse.

    The request must reach the route (in a real app the auth chain then
    answers 401) - a CSRF 403 here would lock out non-browser clients.
    """
    client = _anon()
    response = client.post("/submit", headers={"Origin": "https://evil.example"})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Referer fallback
# ---------------------------------------------------------------------------


def test_post_with_cookie_and_foreign_referer_only_rejected() -> None:
    client = _browser()
    response = client.post("/submit", headers={"Referer": "https://evil.example/login"})
    assert response.status_code == 403
    assert response.json()["error"] == "csrf_origin_rejected"


def test_post_with_cookie_and_same_origin_referer_allowed() -> None:
    client = _browser()
    response = client.post("/submit", headers={"Referer": "http://testserver/form"})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# Allowlist
# ---------------------------------------------------------------------------


def test_post_with_cookie_and_allowlisted_origin_allowed(monkeypatch) -> None:
    monkeypatch.setenv("CERTUS_CSRF_ALLOWED_ORIGINS", "https://app.certus.example")
    client = _browser()
    response = client.post("/submit", headers={"Origin": "https://app.certus.example"})
    assert response.status_code == 200


def test_post_with_cookie_and_allowlisted_but_foreign_origin_still_rejected(
    monkeypatch,
) -> None:
    """The allowlist is additive: unlisted origins stay rejected."""
    monkeypatch.setenv("CERTUS_CSRF_ALLOWED_ORIGINS", "https://app.certus.example")
    client = _browser()
    response = client.post("/submit", headers={"Origin": "https://other.example"})
    assert response.status_code == 403
