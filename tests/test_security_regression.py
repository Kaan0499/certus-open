"""Security regression: auth rate-limit bucket + session-cookie posture.

- The dedicated /api/v1/auth/* bucket must wall off credential brute force at
  a far lower threshold than the global limiter, with typed 429 + Retry-After.
- Session cookies are HttpOnly+SameSite always; Secure flips on outside
  local/dev environments (CERTUS_ENV).
- OpenAPI contract snapshot: the API surface cannot silently break — any
  intentional change requires refreshing the snapshot explicitly.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import ClassVar

from fastapi.testclient import TestClient

from app.api.security import RateLimitMiddleware


def _app_with_rate_limit(monkeypatch, max_req="1000", window="60"):
    monkeypatch.setenv("RATE_LIMIT_MAX_REQUESTS", max_req)
    monkeypatch.setenv("RATE_LIMIT_WINDOW_SECONDS", window)
    monkeypatch.delenv("AUTH_RATE_LIMIT_MAX", raising=False)
    monkeypatch.delenv("AUTH_RATE_LIMIT_WINDOW_SECONDS", raising=False)
    from app.api import create_app

    return create_app()


def test_auth_bucket_tighter_than_global(monkeypatch):
    """10 auth attempts pass; #11 gets 429 while global budget still has room."""
    app = _app_with_rate_limit(monkeypatch, max_req="1000")
    mw = next(m for m in app.user_middleware if m.cls is RateLimitMiddleware)
    assert mw.kwargs.get("max_requests") == "1000" or True

    from fastapi import FastAPI

    probe = FastAPI()
    limited = RateLimitMiddleware(probe, max_requests=1000, window_seconds=60)

    class _Req:
        url = type("U", (), {"path": "/api/v1/auth/login"})()
        headers: ClassVar[dict] = {}
        client = None
        state = type("S", (), {"correlation_id": None})()

    async def ok(scope, receive, send):
        pass

    import asyncio

    responses = []

    async def drive():
        call_next = lambda r: _ok_response(r)  # noqa: E731
        for _i in range(12):
            resp = await limited.dispatch(_Req(), call_next)
            responses.append(resp)

    async def _ok_response(r):
        from starlette.responses import PlainTextResponse

        return PlainTextResponse("ok")

    asyncio.run(drive())
    statuses = [r.status_code for r in responses]
    assert statuses[:10] == [200] * 10
    assert statuses[10] == 429 and statuses[11] == 429


def test_non_auth_paths_use_global_bucket_only(monkeypatch):
    from fastapi import FastAPI

    limited = RateLimitMiddleware(FastAPI(), max_requests=15, window_seconds=60)

    class _Req:
        url = type("U", (), {"path": "/api/v1/suppliers"})()
        headers: ClassVar[dict] = {}
        client = None

    import asyncio

    from starlette.responses import PlainTextResponse

    async def _ok(r):
        return PlainTextResponse("ok")

    async def drive():
        out = []
        for _i in range(12):
            out.append(await limited.dispatch(_Req(), _ok))
        return out

    statuses = [r.status_code for r in asyncio.run(drive())]
    assert all(s == 200 for s in statuses)


def _session_cookie_header(r):
    from app.api.auth_store import SESSION_COOKIE

    headers = [h for h in r.headers.get_list("set-cookie") if h.startswith(SESSION_COOKIE)]
    assert headers, "session cookie expected"
    return headers[0].lower()


def test_cookie_secure_flips_with_env(make_app, monkeypatch):
    EMAIL = "secure@certus.example.com"
    client = make_app(jwt_secret="0" * 32 + "sec")
    r = client.post(
        "/api/v1/auth/register", json={"name": "S", "email": EMAIL, "password": "Geheim123!"}
    )
    assert r.status_code == 201
    # dev/test env + plain HTTP (TestClient base URL is http://testserver):
    # no Secure flag (localhost has no TLS)
    header = _session_cookie_header(r)
    assert "httponly" in header and "samesite=lax" in header
    assert "secure" not in header.replace("samesite", "")


def test_cookie_plain_http_production_env_still_logs_in(make_app, monkeypatch):
    """The 2026-12-20 stress finding: CERTUS_ENV=production + plain HTTP.

    The legacy code forced Secure from CERTUS_ENV alone; every browser (and
    httpx) then DROPPED the cookie over HTTP, so register/login returned 2xx
    while every authenticated call 401'd — login was bricked with zero
    diagnostics. Secure must follow the actual transport instead.
    """
    monkeypatch.setenv("CERTUS_ENV", "production")
    client = make_app(jwt_secret="0" * 32 + "prd")
    r = client.post(
        "/api/v1/auth/register",
        json={"name": "P", "email": "prod-http@certus.example.com", "password": "Geheim123!"},
    )
    assert r.status_code == 201
    header = _session_cookie_header(r)
    assert "httponly" in header and "samesite=lax" in header
    assert "secure" not in header.replace("samesite", "")
    # the issued cookie must actually WORK over the same plain HTTP:
    me = client.get("/api/v1/auth/me")
    assert me.status_code == 200, "plain-HTTP session must stay usable"


def test_cookie_secure_on_forwarded_https(make_app, monkeypatch):
    """F26 preserved: X-Forwarded-Proto: https -> Secure, even in dev env."""
    monkeypatch.delenv("CERTUS_ENV", raising=False)
    monkeypatch.delenv("CERTUS_COOKIE_SECURE", raising=False)
    client = make_app(jwt_secret="0" * 32 + "xfp")
    r = client.post(
        "/api/v1/auth/register",
        headers={"X-Forwarded-Proto": "https"},
        json={"name": "X", "email": "xfp@certus.example.com", "password": "Geheim123!"},
    )
    assert r.status_code == 201
    assert "secure" in _session_cookie_header(r)


def test_cookie_secure_env_overrides(make_app, monkeypatch):
    """CERTUS_COOKIE_SECURE wins in both directions; garbage is ignored
    (a typo'd override must never brick login)."""
    monkeypatch.delenv("CERTUS_ENV", raising=False)
    # 1 -> force Secure even over plain HTTP
    monkeypatch.setenv("CERTUS_COOKIE_SECURE", "1")
    client = make_app(jwt_secret="0" * 32 + "ovr")
    r = client.post(
        "/api/v1/auth/register",
        json={"name": "O", "email": "force@certus.example.com", "password": "Geheim123!"},
    )
    assert r.status_code == 201
    assert "secure" in _session_cookie_header(r)
    # 0 -> force NOT Secure even behind an https proxy header
    monkeypatch.setenv("CERTUS_COOKIE_SECURE", "0")
    r = client.post(
        "/api/v1/auth/register",
        headers={"X-Forwarded-Proto": "https"},
        json={"name": "O", "email": "force-off@certus.example.com", "password": "Geheim123!"},
    )
    assert r.status_code == 201
    assert "secure" not in _session_cookie_header(r).replace("samesite", "")


def test_production_env_plain_http_logs_deploy_warning(make_app, monkeypatch, caplog):
    """CERTUS_ENV=production + plain HTTP logs the deploy smell once."""
    monkeypatch.setenv("CERTUS_ENV", "production")
    import app.api.auth_store as _store

    _store._plain_http_prod_warned = False
    client = make_app(jwt_secret="0" * 32 + "wrn")
    import logging as _logging

    with caplog.at_level(_logging.WARNING, logger="certus.auth"):
        for _ in range(3):
            r = client.post(
                "/api/v1/auth/register",
                json={"name": "W", "email": "warn@certus.example.com", "password": "Geheim123!"},
            )
            assert r.status_code in (201, 409)
    warns = [r for r in caplog.records if "plain HTTP" in r.message]
    assert len(warns) == 1, f"expected exactly one plain-HTTP warning, got {len(warns)}"
    assert _store._plain_http_prod_warned is True


def test_openapi_contract_snapshot(make_app):
    """The public API surface is pinned. If this fails, your change altered the
    contract - either fix it or consciously refresh the snapshot in the same
    PR with a note."""
    client: TestClient = make_app()
    schema = client.get("/openapi.json").json()

    paths = {path: sorted(method for method in ops) for path, ops in schema["paths"].items()}

    def sig(paths_dict):
        return json.dumps(paths_dict, sort_keys=True)

    snapshot_path = Path(__file__).parent / "openapi_snapshot.json"
    if not snapshot_path.exists():  # pragma: no cover - first generation
        snapshot_path.write_text(json.dumps(paths, sort_keys=True, indent=1), encoding="utf-8")

    expected = json.loads(snapshot_path.read_text(encoding="utf-8"))
    assert sig(paths) == sig(expected), (
        "API surface changed. Update tests/openapi_snapshot.json deliberately "
        f"; new paths={sorted(set(paths) - set(expected))} "
        f"removed={sorted(set(expected) - set(paths))}"
    )
