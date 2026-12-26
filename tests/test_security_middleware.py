"""WS-P4: middleware tests.

Builds a throwaway FastAPI app with the security middleware stack (never
touches app/api/main.py) and proves:

- 429 JSON body + Retry-After when the sliding-window budget is exhausted
- the window slides (a request after the window re-arms the budget)
- security headers are present on every response that flows through the
  middleware stack (successes AND handled errors like 4xx; an *unhandled*
  500 is caught by Starlette's ServerErrorMiddleware which wraps user
  middleware — WS-P5's typed exception handler covers that path)
- CORS reflects only the configured origins and refuses wildcard+credentials
- the GDPR deletion endpoint answers 501 before WS-P3 lands
"""

from __future__ import annotations

import time

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from app.api.security import (
    RateLimitMiddleware,
    SecurityHeadersMiddleware,
    build_cors_middleware,
    cors_origins,
    gdpr_router,
)


def _app_with(max_requests: int = 100, window_seconds: int = 60) -> FastAPI:
    app = FastAPI()
    app.add_middleware(
        RateLimitMiddleware, max_requests=max_requests, window_seconds=window_seconds
    )
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(build_cors_middleware(origins=["https://app.example.com"]))

    @app.get("/ping")
    def ping() -> dict:
        return {"ok": True}

    @app.get("/not-found")
    def not_found() -> None:
        raise HTTPException(status_code=404, detail="nope")

    return app


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


def test_rate_limit_429_after_budget_exhausted() -> None:
    app = _app_with(max_requests=3, window_seconds=60)
    client = TestClient(app)
    for _ in range(3):
        assert client.get("/ping").status_code == 200
    response = client.get("/ping")
    assert response.status_code == 429
    body = response.json()
    assert body["error"] == "rate_limit_exceeded"
    assert "Retry-After" in response.headers


def test_rate_limit_window_slides() -> None:
    app = _app_with(max_requests=2, window_seconds=1)
    client = TestClient(app)
    assert client.get("/ping").status_code == 200
    assert client.get("/ping").status_code == 200
    assert client.get("/ping").status_code == 429
    time.sleep(1.1)
    # Window slid: budget re-arms.
    assert client.get("/ping").status_code == 200


def test_rate_limit_ignores_spoofed_forwarded_for() -> None:
    """F18 (security-testing 2026-09-20): XFF is NOT trusted by default.

    A client must not rotate past its budget by forging X-Forwarded-For;
    without an explicit trusted proxy, all requests share the peer's key.
    """
    app = _app_with(max_requests=2, window_seconds=60)
    client = TestClient(app)
    headers = {"X-Forwarded-For": "203.0.113.9"}
    assert client.get("/ping", headers=headers).status_code == 200
    assert client.get("/ping", headers=headers).status_code == 200
    # Spoofed rotation does NOT reset the bucket: same peer, budget exhausted.
    assert client.get("/ping", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 429


def test_rate_limit_honors_forwarded_for_only_behind_trusted_proxy() -> None:
    """F18: XFF is honored ONLY with explicit opt-in AND a trusted peer."""
    app = _app_with(max_requests=2, window_seconds=60)
    # The direct peer of a TestClient request is "testclient"; list it as the
    # trusted proxy to simulate an LB fronting the API.
    app.user_middleware.clear()
    app.middleware_stack = None  # type: ignore[attr-defined]
    app.add_middleware(
        RateLimitMiddleware,
        max_requests=2,
        window_seconds=60,
        trust_forwarded_for=True,
        trusted_proxies={"testclient"},
    )

    @app.get("/ping2")
    def ping2() -> dict:
        return {"ok": True}

    client = TestClient(app)
    headers = {"X-Forwarded-For": "203.0.113.9"}
    assert client.get("/ping2", headers=headers).status_code == 200
    assert client.get("/ping2", headers=headers).status_code == 200
    # Different (trusted-chain) client IP -> own budget.
    assert client.get("/ping2", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 200
    # First client IP exhausted.
    assert client.get("/ping2", headers=headers).status_code == 429


# ---------------------------------------------------------------------------
# Security headers
# ---------------------------------------------------------------------------


def test_security_headers_on_success() -> None:
    client = TestClient(_app_with())
    response = client.get("/ping")
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"
    assert response.headers["Strict-Transport-Security"].startswith("max-age=31536000")
    assert "default-src 'self'" in response.headers["Content-Security-Policy"]
    assert response.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert "camera=()" in response.headers["Permissions-Policy"]


def test_security_headers_on_handled_error() -> None:
    """Headers must be present on 4xx responses (they flow through the stack)."""
    client = TestClient(_app_with())
    response = client.get("/not-found")
    assert response.status_code == 404
    assert response.headers.get("X-Content-Type-Options") == "nosniff"
    assert response.headers.get("X-Frame-Options") == "DENY"


# ---------------------------------------------------------------------------
# CORS
# ---------------------------------------------------------------------------


def test_cors_reflects_configured_origin() -> None:
    client = TestClient(_app_with())
    response = client.get("/ping", headers={"Origin": "https://app.example.com"})
    assert response.headers.get("access-control-allow-origin") == "https://app.example.com"


def test_cors_preflight_answered_for_allowed_origin() -> None:
    client = TestClient(_app_with())
    response = client.options(
        "/ping",
        headers={
            "Origin": "https://app.example.com",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert response.status_code == 200
    assert response.headers.get("access-control-allow-origin") == "https://app.example.com"


def test_cors_blocks_unlisted_origin() -> None:
    client = TestClient(_app_with())
    response = client.get("/ping", headers={"Origin": "https://evil.example.net"})
    assert response.headers.get("access-control-allow-origin") is None


def test_cors_origins_parser() -> None:
    assert cors_origins("https://a.example.com, https://b.example.com") == [
        "https://a.example.com",
        "https://b.example.com",
    ]
    assert cors_origins("") == []
    assert cors_origins(None) == []


def test_cors_refuses_wildcard() -> None:
    with pytest.raises(ValueError):
        build_cors_middleware(origins=["*"])


# ---------------------------------------------------------------------------
# GDPR
# ---------------------------------------------------------------------------


def test_gdpr_deletion_is_wired_not_stubbed() -> None:
    """The erasure endpoint is IMPLEMENTED (the old 501 stub is gone).

    F19 (security-testing 2026-09-20): outside JWT operator mode the endpoint
    FAILS CLOSED with a 403 - a bare (non-JWT) app must never reach the
    executor for an arbitrary tenant id, so the anonymous posture changed
    from 404-executor-reached to 403-authorization-denied.
    """
    app = FastAPI()
    app.include_router(gdpr_router)
    client = TestClient(app)
    import uuid as _uuid

    unknown = str(_uuid.uuid4())
    response = client.post(
        "/api/v1/tenant/data:deletion",
        json={"tenant_id": unknown, "confirmed": True},
    )
    assert response.status_code == 403, response.text


def test_gdpr_deletion_requires_confirmation() -> None:
    app = FastAPI()
    app.include_router(gdpr_router)
    client = TestClient(app)
    response = client.post(
        "/api/v1/tenant/data:deletion",
        json={"tenant_id": "tenant-1", "confirmed": False},
    )
    assert response.status_code == 400


def test_gdpr_deletion_requires_tenant_id() -> None:
    app = FastAPI()
    app.include_router(gdpr_router)
    client = TestClient(app)
    response = client.post(
        "/api/v1/tenant/data:deletion",
        json={"tenant_id": "   ", "confirmed": True},
    )
    assert response.status_code == 400
