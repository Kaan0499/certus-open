"""Auth endpoints (app/api/routes_auth.py) against the UI contract.

Drives the standalone router exactly as the lead mounts it: a bare FastAPI
app with a database-backed ``AuthStore`` on an isolated SQLite file under
``tmp_path`` so no repo state is touched. The cookie is the session carrier;
TestClient stores and resends it like a browser.
"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import db.models  # noqa: F401 - register tables on the ONE Base
from app.api.auth_store import AuthStore
from app.api.routes_auth import SESSION_COOKIE, create_auth_router
from db.base import Base

EMAIL = "hans.mueller@certus.example.com"
NAME = "Hans Müller"
PASSWORD = "Geheim123!"

# Password with exactly 7 chars -> must be a German 422.
SHORT_PASSWORD = "1234567"

_ENGINES: dict[str, object] = {}


def _engine_for(db_file: str):
    """One SQLite engine per db file so routers sharing a file share users."""
    path = str(db_file)
    if path not in _ENGINES:
        engine = create_engine(f"sqlite:///{path}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(engine)
        _ENGINES[path] = engine
    return _ENGINES[path]


def _client(tmp_path, users_file: str = "auth.db") -> TestClient:
    app = FastAPI(title="auth-test")
    store = AuthStore(sessionmaker(bind=_engine_for(tmp_path / users_file), expire_on_commit=False))
    app.include_router(create_auth_router(store=store))
    return TestClient(app)


def _register(client: TestClient, email: str = EMAIL) -> TestClient:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": NAME, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return client


class TestRegister:
    def test_register_creates_user_and_session(self, tmp_path):
        client = _client(tmp_path)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": NAME, "email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert set(body) == {"user"}
        user = body["user"]
        assert set(user) == {"id", "name", "email", "role"}
        assert user["name"] == NAME
        assert user["email"] == EMAIL
        assert user["id"].startswith("usr_")
        # H-3: the self-service registrant OWNS the fresh org -> admin tier
        # (the org-level market switch is admin-gated).
        assert user["role"] == "admin"
        assert SESSION_COOKIE in client.cookies
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["user"] == user

    def test_register_never_exposes_password_material(self, tmp_path):
        client = _client(tmp_path)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": NAME, "email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 201
        assert "password" not in resp.text
        assert "hash" not in resp.text
        assert "salt" not in resp.text

    def test_register_normalizes_email_to_lowercase(self, tmp_path):
        client = _client(tmp_path)
        _register(client, email="Hans.Mueller@Certus.Example.COM")
        user = client.get("/api/v1/auth/me").json()["user"]
        assert user["email"] == EMAIL

    def test_register_duplicate_email_is_409(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": "Zweiter", "email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 409
        assert resp.json()["detail"] == "E-Mail-Adresse ist bereits registriert."

    def test_register_short_password_is_422_with_german_detail(self, tmp_path):
        client = _client(tmp_path)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": NAME, "email": EMAIL, "password": SHORT_PASSWORD},
        )
        assert resp.status_code == 422
        assert resp.json()["detail"] == "Passwort muss mindestens 8 Zeichen lang sein."

    def test_register_empty_name_is_422(self, tmp_path):
        client = _client(tmp_path)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": "", "email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 422


class TestLogin:
    def test_login_ok_sets_session(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        client2 = _client(tmp_path)  # fresh client, no cookie yet
        resp = client2.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        user = resp.json()["user"]
        assert set(user) == {"id", "name", "email", "role"}
        assert user["role"] == "admin"
        assert SESSION_COOKIE in client2.cookies
        assert client2.get("/api/v1/auth/me").json()["user"] == user

    def test_login_wrong_password_is_401(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": "falsches-passwort"},
        )
        assert resp.status_code == 401
        assert "Passwort" in resp.json()["detail"]

    def test_login_unknown_email_is_401(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "niemand@certus.example.com", "password": PASSWORD},
        )
        assert resp.status_code == 401
        assert "E-Mail-Adresse" in resp.json()["detail"]

    def test_login_does_not_set_cookie_on_failure(self, tmp_path):
        _register(_client(tmp_path))
        client = _client(tmp_path)  # fresh client: no cookie from register
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": "falsch"},
        )
        assert resp.status_code == 401
        assert SESSION_COOKIE not in client.cookies


class TestMe:
    def test_me_without_cookie_is_401(self, tmp_path):
        client = _client(tmp_path)
        resp = client.get("/api/v1/auth/me")
        assert resp.status_code == 401
        assert resp.json()["detail"] == "Nicht angemeldet."

    def test_me_with_invalid_cookie_is_401(self, tmp_path):
        client = _client(tmp_path)
        client.cookies.set(SESSION_COOKIE, "kaputter-token")
        assert client.get("/api/v1/auth/me").status_code == 401


class TestLogout:
    def test_logout_clears_cookie_and_session(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        resp = client.post("/api/v1/auth/logout")
        assert resp.status_code == 204
        assert SESSION_COOKIE not in client.cookies
        assert client.get("/api/v1/auth/me").status_code == 401

    def test_logout_without_session_is_204(self, tmp_path):
        client = _client(tmp_path)
        assert client.post("/api/v1/auth/logout").status_code == 204

    def test_login_after_logout_works(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        client.post("/api/v1/auth/logout")
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 200


class TestPersistence:
    def test_user_survives_router_recreation(self, tmp_path):
        _register(_client(tmp_path))
        fresh = _client(tmp_path)  # new AuthStore, same users file
        resp = fresh.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 200, resp.text
        assert fresh.get("/api/v1/auth/me").json()["user"]["email"] == EMAIL

    def test_users_persisted_with_argon2id_hash(self, tmp_path):
        client = _client(tmp_path)
        _register(client)
        # The user row lives in the isolated DB with an argon2id PHC hash -
        # never plaintext, never a recoverable encoding.
        import sqlalchemy as sa

        engine = _engine_for(tmp_path / "auth.db")
        with engine.connect() as conn:
            row = conn.execute(
                sa.text("SELECT password_hash FROM users WHERE email = :e"),
                {"e": EMAIL.lower()},
            ).scalar()
        assert row is not None
        assert row.startswith("$argon2id$")
        assert PASSWORD not in row

    def test_two_routers_share_one_file(self, tmp_path):
        client_a = _client(tmp_path, users_file="shared.json")
        client_b = _client(tmp_path, users_file="shared.json")
        _register(client_a)
        _register(client_b, email="zweite@certus.example.com")
        resp = client_b.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 200
