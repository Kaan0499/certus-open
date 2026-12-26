"""Security-hardening tests for the Certus API surface.

The gate is env-gated and non-breaking: ``CERTUS_AUTH_TOKEN`` unset/empty
keeps today's anonymous behaviour; set, every ``/api/v1/*`` route requires
``Authorization: Bearer <token>`` or ``X-API-Key: <token>``. All env vars
are read at ``create_app()`` time, so each test builds its own app instance
AFTER setting the env (never a module-level app).
"""

from __future__ import annotations

from fastapi.testclient import TestClient

from tests.test_t10_orchestrator import (
    ONLV,
)

TOKEN = "test-secret-token"

CORS_HEADER = "access-control-allow-origin"


def _app(make_app, *, passed=True):
    return make_app(passed=passed).app


def _upload_multipart(client, *, headers=None) -> object:
    with open(ONLV, "rb") as fh:
        return client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
            headers=headers,
        )


class TestNoTokenMode:
    """Regression guard: without CERTUS_AUTH_TOKEN the API stays anonymous."""

    def test_all_routes_reachable_without_auth(self, make_app, monkeypatch):
        monkeypatch.delenv("CERTUS_AUTH_TOKEN", raising=False)
        client = TestClient(_app(make_app))
        assert client.get("/api/v1/ledger").status_code == 200
        assert _upload_multipart(client).status_code == 200

    def test_no_hsts_without_token(self, make_app, monkeypatch):
        monkeypatch.delenv("CERTUS_AUTH_TOKEN", raising=False)
        client = TestClient(_app(make_app))
        resp = client.get("/api/v1/ledger")
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "strict-transport-security" not in resp.headers


class TestTokenMode:
    def _client(self, make_app, monkeypatch):
        monkeypatch.setenv("CERTUS_AUTH_TOKEN", TOKEN)
        return TestClient(_app(make_app))

    def test_401_without_header(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        assert client.get("/api/v1/ledger").status_code == 401
        assert _upload_multipart(client).status_code == 401

    def test_200_with_bearer_header(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        headers = {"Authorization": f"Bearer {TOKEN}"}
        assert client.get("/api/v1/ledger", headers=headers).status_code == 200
        assert _upload_multipart(client, headers=headers).status_code == 200

    def test_200_with_x_api_key_header(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        headers = {"X-API-Key": TOKEN}
        assert client.get("/api/v1/ledger", headers=headers).status_code == 200
        assert _upload_multipart(client, headers=headers).status_code == 200

    def test_401_with_wrong_token(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        headers = {"Authorization": "Bearer wrong-token"}
        assert client.get("/api/v1/ledger", headers=headers).status_code == 401
        assert _upload_multipart(client, headers=headers).status_code == 401

    def test_401_with_wrong_x_api_key(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        resp = client.get("/api/v1/ledger", headers={"X-API-Key": "wrong-token"})
        assert resp.status_code == 401

    def test_security_headers_present(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        resp = client.get("/api/v1/ledger", headers={"Authorization": f"Bearer {TOKEN}"})
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff"
        assert resp.headers.get("x-frame-options") == "DENY"
        assert resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert resp.headers.get("strict-transport-security") == (
            "max-age=31536000; includeSubDomains"
        )


class TestCors:
    ORIGINS = "http://localhost:5173,http://localhost:5174"

    def _client(self, make_app, monkeypatch, origins=ORIGINS):
        monkeypatch.setenv("CERTUS_CORS_ORIGINS", origins)
        return TestClient(_app(make_app))

    def test_allowed_origin_echoed(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        resp = client.get("/api/v1/ledger", headers={"Origin": "http://localhost:5173"})
        assert resp.status_code == 200
        assert resp.headers.get(CORS_HEADER) == "http://localhost:5173"

    def test_disallowed_origin_not_echoed(self, make_app, monkeypatch):
        client = self._client(make_app, monkeypatch)
        resp = client.get("/api/v1/ledger", headers={"Origin": "http://evil.example"})
        assert resp.status_code == 200
        assert CORS_HEADER not in resp.headers

    def test_no_cors_middleware_when_unset(self, make_app, monkeypatch):
        monkeypatch.delenv("CERTUS_CORS_ORIGINS", raising=False)
        client = TestClient(_app(make_app))
        resp = client.get("/api/v1/ledger", headers={"Origin": "http://localhost:5173"})
        assert resp.status_code == 200
        assert CORS_HEADER not in resp.headers
