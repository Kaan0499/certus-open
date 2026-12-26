"""Org market setting (P1d): register threading + /api/v1/org/market endpoints.

Drives the REAL DB-backed app via ``make_app`` (Postgres test DB, truncate
isolation): register with market=de creates the org with market "de"
(verified via /auth/me + the new GET endpoint), PATCH updates/validates, and
unauthenticated access is a 401 once JWT auth is enabled.
"""

from __future__ import annotations

from sqlalchemy import select

from db.models import Organization

JWT = "p1d-test-secret-0123456789abcdef"  # >= 32 chars, enables the auth gate
EMAIL_DE = "max.mustermann@musterbau.example.com"
NAME_DE = "Max Mustermann"
EMAIL_AT = "hans.alpen@alpenbau-demo.example.com"
NAME_AT = "Hans Alpen"
PASSWORD = "Musterbau-Demo-2026!"


def _register(client, email: str, name: str, market: str | None = None):
    body: dict = {"name": name, "email": email, "password": PASSWORD}
    if market is not None:
        body["market"] = market
    return client.post("/api/v1/auth/register", json=body)


class TestRegisterMarket:
    def test_register_market_de_creates_org_with_market_de(self, make_app):
        client = make_app(jwt_secret=JWT)
        resp = _register(client, EMAIL_DE, NAME_DE, market="de")
        assert resp.status_code == 201, resp.text
        # Wire pin: /auth/me answers {user: {id, name, email, role}}.
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["user"]["email"] == EMAIL_DE.lower()
        assert set(me.json()["user"]) == {"id", "name", "email", "role"}
        # the self-service registrant OWNS the fresh org: admin tier
        assert me.json()["user"]["role"] == "admin"
        # The fresh org's market setting is visible on the new endpoint.
        market = client.get("/api/v1/org/market")
        assert market.status_code == 200, market.text
        assert market.json() == {"market": "de"}

    def test_register_without_market_defaults_to_at(self, make_app):
        client = make_app(jwt_secret=JWT)
        resp = _register(client, EMAIL_AT, NAME_AT)
        assert resp.status_code == 201, resp.text
        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["user"]["email"] == EMAIL_AT.lower()
        market = client.get("/api/v1/org/market")
        assert market.status_code == 200
        assert market.json() == {"market": "at"}

    def test_register_invalid_market_is_422(self, make_app):
        client = make_app(jwt_secret=JWT)
        resp = _register(client, "x@y.example.com", "X Y", market="fr")
        assert resp.status_code == 422

    def test_register_uppercase_market_is_rejected(self, make_app):
        client = make_app(jwt_secret=JWT)
        resp = _register(client, "x2@y.example.com", "X Y", market="DE")
        assert resp.status_code == 422


class TestOrgMarketEndpoint:
    def test_patch_updates_and_reads_back(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch("/api/v1/org/market", json={"market": "de"})
        assert r.status_code == 200, r.text
        assert r.json() == {"market": "de"}
        assert client.get("/api/v1/org/market").json() == {"market": "de"}
        # and back
        r = client.patch("/api/v1/org/market", json={"market": "at"})
        assert r.status_code == 200
        assert r.json() == {"market": "at"}

    def test_patch_invalid_market_is_422(self, make_app):
        client = make_app(jwt_secret=JWT)
        _register(client, EMAIL_AT, NAME_AT)
        r = client.patch("/api/v1/org/market", json={"market": "ch"})
        assert r.status_code == 422
        # org unchanged
        assert client.get("/api/v1/org/market").json() == {"market": "at"}

    def test_get_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert client.get("/api/v1/org/market").status_code == 401

    def test_patch_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        r = client.patch("/api/v1/org/market", json={"market": "de"})
        assert r.status_code == 401

    def test_patch_by_non_admin_is_403(self, make_app, db_session):
        """Role gate (W4-F): the market switch changes the compliance rule
        set for the WHOLE org, so it is admin-only - a reviewer-tier member
        READS the market (the TopBar chip is ambient metadata for everyone)
        but can never flip it."""
        from app.api.auth_store import _hash_password
        from db.models import User
        from db.models.enums import UserRole

        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        org = db_session.scalar(select(Organization).where(Organization.name == NAME_AT))
        assert org is not None
        db_session.add(
            User(
                org_id=org.id,
                email="reviewer@alpenbau-demo.example.com",
                full_name="Review Rini",
                role=UserRole.REVIEWER,
                password_hash=_hash_password(PASSWORD),
                is_active=True,
                auth_version=0,
            )
        )
        db_session.commit()
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "reviewer@alpenbau-demo.example.com", "password": PASSWORD},
        )
        assert login.status_code == 200, login.text
        assert login.json()["user"]["role"] == "reviewer"

        # reads stay open to every authenticated member
        assert client.get("/api/v1/org/market").status_code == 200
        # the switch itself is admin-only
        r = client.patch("/api/v1/org/market", json={"market": "de"})
        assert r.status_code == 403, r.text
        assert client.get("/api/v1/org/market").json() == {"market": "at"}

    def test_two_orgs_have_independent_markets(self, make_app):
        client_a = make_app(jwt_secret=JWT)
        client_b = make_app(jwt_secret=JWT)
        assert _register(client_a, EMAIL_DE, NAME_DE, market="de").status_code == 201
        assert _register(client_b, EMAIL_AT, "Andere Bau GmbH", market=None).status_code == 201
        assert client_a.get("/api/v1/org/market").json() == {"market": "de"}
        assert client_b.get("/api/v1/org/market").json() == {"market": "at"}


class TestDbLevel:
    def test_organization_market_column_written(self, make_app, sync_session_factory):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_DE, NAME_DE, market="de").status_code == 201
        with sync_session_factory() as session:
            org = session.scalar(select(Organization).where(Organization.name == NAME_DE))
        assert org is not None
        assert org.market == "de"


class TestDemoSeedTenants:
    def test_default_tenant_is_alpenbau_at(self):
        from scripts.demo_seed import DEMO_OWNER, TENANTS

        assert TENANTS["at"]["email"] == DEMO_OWNER["email"]
        assert TENANTS["at"]["name"] == "Alpenbau Demo GmbH"
        assert TENANTS["at"]["market"] == "at"

    def test_musterbau_tenant_is_german(self):
        from scripts.demo_seed import TENANTS

        de = TENANTS["de"]
        assert de["name"] == "Musterbau GmbH"
        assert de["email"] == "demo@musterbau.example.com"
        assert de["market"] == "de"
        assert 3 <= len(de["suppliers"]) <= 4
        assert all(s["email"].endswith(".example.com") for s in de["suppliers"])
        at_ids = {s["supplier_id"] for s in TENANTS["at"]["suppliers"]}
        de_ids = {s["supplier_id"] for s in de["suppliers"]}
        assert de_ids.isdisjoint(at_ids)
