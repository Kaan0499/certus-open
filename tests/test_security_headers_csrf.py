"""Regression tests: Adversarial Review 2026-09 §5.3 (CSRF) + §5.4 (COOP/COEP).

§5.3 — the CSRF Origin/Referer check on state-changing requests must block
cross-site cookie-authenticated calls without locking out any legitimate API
client. Locks in the full contract:

- POST with session cookie + evil Origin                    -> 403
- POST with session cookie + allowlisted Origin             -> reaches the route
- POST with session cookie + no Origin/Referer (curl, CI)   -> reaches the route
- Bearer-token POST with evil Origin (+ cookie present)     -> reaches the route
- GET is never blocked, even with evil Origin + cookie
- CERTUS_ALLOWED_ORIGINS alias + built-in Vite dev origins

§5.4 — cross-origin isolation headers on the canonical setup_security stack:

- Cross-Origin-Opener-Policy: same-origin ALWAYS present
- Cross-Origin-Embedder-Policy ABSENT by default (Stripe Checkout /
  Google OAuth embeds must keep working)
- Cross-Origin-Embedder-Policy present when CERTUS_COEP=1
- X-Content-Type-Options: nosniff present

Throwaway FastAPI apps only (never touches app/api/main.py, needs no
database — the shared Postgres test DB stays untouched).
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.security import setup_security

#: The HttpOnly session cookie the auth layer sets; its PRESENCE is what
#: brings a state-changing request into scope of the Origin check.
_SESSION_COOKIE = {"certus_session": "browser-session-token"}
_EVIL_ORIGIN = "https://evil.example"


def _csrf_app() -> FastAPI:
    """App with the CANONICAL setup_security stack (COOP/COEP + CSRF wired).

    Regression guard for Adversarial Review §5.3: the Origin check must be
    registered by ``setup_security`` itself — not only added ad hoc in tests —
    so the production app cannot silently ship without it.
    """
    app = FastAPI()
    setup_security(app)

    @app.post("/submit")
    def submit() -> dict:
        return {"ok": True}

    @app.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    return app


def _headers_app() -> FastAPI:
    """App with the canonical security-header wiring (setup_security)."""
    app = FastAPI()
    setup_security(app)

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
# §5.3 — CSRF Origin check: block the attack, never the API
# ---------------------------------------------------------------------------


def test_adversarial_5_3_post_cookie_evil_origin_rejected_403() -> None:
    """A forged cross-site POST carrying the session cookie is a 403."""
    response = _browser().post("/submit", headers={"Origin": _EVIL_ORIGIN})
    assert response.status_code == 403
    assert response.json()["error"] == "csrf_origin_rejected"


def test_adversarial_5_3_post_cookie_allowed_origin_reaches_auth_chain() -> None:
    """Same-origin cookie POST passes the CSRF layer into the auth chain."""
    response = _browser().post("/submit", headers={"Origin": "http://testserver"})
    # 200 = the route ran; the CSRF layer did not intercept.
    assert response.status_code == 200


def test_adversarial_5_3_post_cookie_no_origin_not_blocked() -> None:
    """Cookie + no Origin/Referer: curl / server-to-server stay unblocked."""
    response = _browser().post("/submit")
    assert response.status_code == 200


def test_adversarial_5_3_bearer_post_evil_origin_not_blocked() -> None:
    """Bearer-auth requests are exempt: no ambient credential, no CSRF risk.

    Even with a cookie present the Authorization header opts the request out
    of the Origin check - an allowlist misconfiguration must never lock out
    API clients.
    """
    response = _browser().post(
        "/submit", headers={"Origin": _EVIL_ORIGIN, "Authorization": "Bearer jwt-token"}
    )
    assert response.status_code == 200


def test_adversarial_5_3_no_cookie_no_auth_flows_to_auth_handling() -> None:
    """No cookie AND no Authorization header: not the CSRF layer's business.

    The request reaches the route (a real app then answers 401) - never a
    misleading 403 from the CSRF layer.
    """
    response = _anon().post("/submit", headers={"Origin": _EVIL_ORIGIN})
    assert response.status_code == 200


def test_adversarial_5_3_get_with_evil_origin_and_cookie_never_blocked() -> None:
    """Safe methods cannot change state - never blocked, cookie or not."""
    response = _browser().get("/ping", headers={"Origin": _EVIL_ORIGIN})
    assert response.status_code == 200


def test_adversarial_5_3_certus_allowed_origins_alias_honored(monkeypatch) -> None:
    """The task-named alias CERTUS_ALLOWED_ORIGINS is part of the allowlist."""
    monkeypatch.setenv("CERTUS_ALLOWED_ORIGINS", "https://tunnel.demo.example")
    response = _browser().post("/submit", headers={"Origin": "https://tunnel.demo.example"})
    assert response.status_code == 200


def test_adversarial_5_3_vite_dev_origin_allowed_by_default(monkeypatch) -> None:
    """localhost:5173 (Vite dev server) is trusted out of the box."""
    monkeypatch.delenv("CERTUS_CSRF_ALLOWED_ORIGINS", raising=False)
    monkeypatch.delenv("CERTUS_ALLOWED_ORIGINS", raising=False)
    response = _browser().post("/submit", headers={"Origin": "http://localhost:5173"})
    assert response.status_code == 200


# ---------------------------------------------------------------------------
# §5.4 — COOP always, COEP opt-in, core headers
# ---------------------------------------------------------------------------


def test_adversarial_5_4_coop_header_always_present() -> None:
    response = TestClient(_headers_app()).get("/ping")
    assert response.headers["Cross-Origin-Opener-Policy"] == "same-origin"


def test_adversarial_5_4_coep_absent_by_default(monkeypatch) -> None:
    """COEP stays OFF unless CERTUS_COEP=1 (Stripe/OAuth embed safety)."""
    monkeypatch.delenv("CERTUS_COEP", raising=False)
    response = TestClient(_headers_app()).get("/ping")
    assert "Cross-Origin-Embedder-Policy" not in response.headers


def test_adversarial_5_4_coep_present_with_env_flag(monkeypatch) -> None:
    monkeypatch.setenv("CERTUS_COEP", "1")
    response = TestClient(_headers_app()).get("/ping")
    assert response.headers["Cross-Origin-Embedder-Policy"] == "credentialless"


def test_adversarial_5_4_nosniff_present() -> None:
    response = TestClient(_headers_app()).get("/ping")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
