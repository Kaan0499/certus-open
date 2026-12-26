"""M1: per-tenant API keys - hashed at rest, scoped, rotatable, revocable.

Drives the real DB-backed app (``make_app``) exactly like test_team_roles:
the management surface runs with JWT auth (admin sessions), the machine
seam proves that a ``certus_``-prefixed credential authenticates on
protected endpoints (``/api/v1/ledger`` via auth_guard, ``/api/v1/suppliers``
via require_role("reviewer")) without a browser session.
"""

from __future__ import annotations

import hashlib
import re
import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from db.models import AuditLog, Organization, User
from spec.contracts.base import new_id, utc_now

JWT_SECRET = "unit-test-secret-m1-api-keys-integration!"  # >= 32 chars
PASSWORD = "Geheim123!"
ADMIN_EMAIL = "admin@certus.example.com"
REVIEWER_EMAIL = "reviewer@certus.example.com"

_KEY_FORMAT = re.compile(r"^certus_[0-9a-f]{8}_[0-9a-f]{32}$")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _register(client: TestClient, email: str = ADMIN_EMAIL, name: str = "Hans Admin") -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text


def _create_key(client: TestClient, name: str = "Integration", scope: str = "read_write") -> dict:
    resp = client.post("/api/v1/api-keys", json={"name": name, "scope": scope})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def _admin_org_id(db_session_factory, email: str = ADMIN_EMAIL) -> str:
    with db_session_factory() as session:
        admin = session.scalar(select(User).where(User.email == email))
        assert admin is not None
        return str(admin.org_id)


def _seed_reviewer(db_session_factory, email: str = REVIEWER_EMAIL) -> None:
    """A second team member (reviewer) in the admin's org, seeded directly."""
    from app.api.auth_store import hash_password
    from db.models.enums import UserRole

    with db_session_factory() as session:
        admin = session.scalar(select(User).where(User.email == ADMIN_EMAIL))
        assert admin is not None
        session.add(
            User(
                id=new_id("usr"),
                org_id=admin.org_id,
                email=email,
                full_name="Renate Reviewer",
                role=UserRole.REVIEWER,
                password_hash=hash_password(PASSWORD),
                auth_version=0,
                is_active=True,
            )
        )
        session.commit()


def _login(client: TestClient, email: str, password: str = PASSWORD) -> None:
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text


def _seed_foreign_org_key(db_session_factory) -> tuple[str, str]:
    """A second org with its own key, seeded directly (owner bypasses RLS)."""
    from core.api_keys import generate_key

    with db_session_factory() as session:
        org = Organization(name="Org B", slug=f"org-b-{uuid.uuid4().hex[:8]}")
        session.add(org)
        session.flush()
        visible, row = generate_key(str(org.id), "Org B Key", "read")
        session.add(row)
        session.commit()
        return str(org.id), visible


# ---------------------------------------------------------------------------
# lifecycle: create / list / storage
# ---------------------------------------------------------------------------


class TestKeyLifecycle:
    def test_create_returns_full_key_exactly_once(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="M2M Batch", scope="read_write")

        assert _KEY_FORMAT.fullmatch(created["key"]), created["key"]
        assert len(created["key"]) == 48
        view = created["api_key"]
        assert view["key_prefix"] == created["key"][:12]
        assert view["name"] == "M2M Batch"
        assert view["scope"] == "read_write"
        assert view["revoked_at"] is None
        # the raw key material never appears in the row info
        assert "key" not in view or view.get("key") is None
        assert "key_hash" not in view
        assert created["key"] not in str(view)

    def test_listing_shows_prefix_never_secret_or_hash(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client)

        listed = client.get("/api/v1/api-keys")
        assert listed.status_code == 200, listed.text
        keys = listed.json()["keys"]
        assert len(keys) == 1
        assert keys[0]["id"] == created["api_key"]["id"]
        assert keys[0]["key_prefix"] == created["key"][:12]
        assert "key_hash" not in keys[0]
        assert "key" not in keys[0]
        assert created["key"] not in listed.text

    def test_db_stores_hash_never_plaintext(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="Hash Check")
        visible = created["key"]

        from db.models import ApiKey

        with db_session_factory() as session:
            row = session.scalar(select(ApiKey).where(ApiKey.name == "Hash Check"))
            assert row is not None
            assert row.key_hash == hashlib.sha256(visible.encode("utf-8")).hexdigest()
            assert len(row.key_hash) == 64
            # plaintext must not rest anywhere on the row
            stored = f"{row.name}|{row.key_prefix}|{row.key_hash}|{row.scope}"
            assert visible not in stored
            assert row.key_hash != visible

    def test_invalid_scope_is_422_german(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        resp = client.post("/api/v1/api-keys", json={"name": "X", "scope": "admin"})
        assert resp.status_code == 422
        assert "read" in resp.json()["detail"]

    def test_empty_name_is_422_german(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        resp = client.post("/api/v1/api-keys", json={"name": "  "})
        assert resp.status_code == 422
        assert "Name" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# machine authentication seam
# ---------------------------------------------------------------------------


class TestKeyAuthentication:
    def test_bearer_key_authenticates_protected_request(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client)

        # cookie-less client: no credentials is a 401 in require_auth mode
        fresh = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        assert fresh.get("/api/v1/ledger").status_code == 401
        resp = client.get("/api/v1/ledger", headers=_bearer(created["key"]))
        assert resp.status_code == 200, resp.text

    def test_x_api_key_header_authenticates(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client)

        resp = client.get("/api/v1/ledger", headers={"X-API-Key": created["key"]})
        assert resp.status_code == 200, resp.text

    def test_invalid_key_is_401_never_anonymous(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        _create_key(client)

        assert (
            client.get("/api/v1/ledger", headers=_bearer("certus_deadbeef_ff")).status_code == 401
        )
        # in dev mode (no JWT) an explicit but wrong key must ALSO be a 401,
        # never a silent downgrade to the anonymous default tenant.
        anon = make_app()
        resp = anon.get("/api/v1/ledger", headers=_bearer("certus_deadbeef_ff"))
        assert resp.status_code == 401

    def test_non_key_credentials_unchanged(self, make_app):
        """Bearer JWT + static-token style requests keep the old paths."""
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        # session JWT (cookie) still works on the auth surface
        assert client.get("/api/v1/auth/me").status_code == 200
        # a non-certus bearer on a cookie-less client is just an invalid JWT
        # (401), not a key; the cookie wins over a Bearer header as before
        fresh = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        assert fresh.get("/api/v1/ledger", headers=_bearer("jwt-ish-token")).status_code == 401

    def test_last_used_at_recorded(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="Used Key")

        assert client.get("/api/v1/ledger", headers=_bearer(created["key"])).status_code == 200

        from db.models import ApiKey

        with db_session_factory() as session:
            row = session.scalar(select(ApiKey).where(ApiKey.name == "Used Key"))
            assert row is not None
            assert row.last_used_at is not None

    def test_read_scope_is_read_only(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="Nur Lesen", scope="read")
        headers = _bearer(created["key"])

        assert client.get("/api/v1/ledger", headers=headers).status_code == 200
        resp = client.post(
            "/api/v1/suppliers",
            json={"name": "B Belgor Bau", "email": "b@belgor.example.com"},
            headers=headers,
        )
        assert resp.status_code == 403  # estimator < reviewer

    def test_read_write_scope_satisfies_reviewer(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="RW", scope="read_write")
        headers = _bearer(created["key"])

        resp = client.post(
            "/api/v1/suppliers",
            json={"name": "Belgor Bau GmbH", "email": "angebote@belgor-bau.example.com"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text


# ---------------------------------------------------------------------------
# revocation
# ---------------------------------------------------------------------------


class TestRevocation:
    def test_revoked_key_is_rejected(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client)
        key_id = created["api_key"]["id"]
        headers = _bearer(created["key"])
        assert client.get("/api/v1/ledger", headers=headers).status_code == 200

        assert client.delete(f"/api/v1/api-keys/{key_id}").status_code == 204
        assert client.get("/api/v1/ledger", headers=headers).status_code == 401

        listed = client.get("/api/v1/api-keys").json()["keys"]
        assert listed[0]["revoked_at"] is not None

    def test_double_revoke_is_409(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        key_id = _create_key(client)["api_key"]["id"]

        assert client.delete(f"/api/v1/api-keys/{key_id}").status_code == 204
        resp = client.delete(f"/api/v1/api-keys/{key_id}")
        assert resp.status_code == 409
        assert "bereits widerrufen" in resp.json()["detail"]

    def test_delete_unknown_key_is_404(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        resp = client.delete(f"/api/v1/api-keys/{uuid.uuid4()}")
        assert resp.status_code == 404

    def test_expired_key_resolves_to_none(self, db_session, bootstrap_org):
        from core.api_keys import find_key, generate_key

        visible, row = generate_key(bootstrap_org, "Abgelaufen", "read")
        row.expires_at = utc_now() - timedelta(hours=1)
        db_session.add(row)
        db_session.commit()

        assert find_key(db_session, visible) is None
        assert find_key(db_session, "certus_bogus_key") is None
        assert find_key(db_session, "no-prefix-at-all") is None


# ---------------------------------------------------------------------------
# rotation
# ---------------------------------------------------------------------------


class TestRotation:
    def test_rotate_old_key_dies_new_key_works(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="Rotation", scope="read_write")
        key_id = created["api_key"]["id"]

        resp = client.post(f"/api/v1/api-keys/{key_id}/rotate")
        assert resp.status_code == 201, resp.text
        body = resp.json()
        assert body["revoked_id"] == key_id
        assert body["key"] != created["key"]
        assert _KEY_FORMAT.fullmatch(body["key"])
        assert body["api_key"]["key_prefix"] == body["key"][:12]
        assert body["api_key"]["name"] == "Rotation"
        assert body["api_key"]["scope"] == "read_write"

        assert client.get("/api/v1/ledger", headers=_bearer(created["key"])).status_code == 401
        assert client.get("/api/v1/ledger", headers=_bearer(body["key"])).status_code == 200

    def test_rotate_unknown_key_is_404(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        resp = client.post(f"/api/v1/api-keys/{uuid.uuid4()}/rotate")
        assert resp.status_code == 404


# ---------------------------------------------------------------------------
# tenant isolation (RLS / org scoping)
# ---------------------------------------------------------------------------


class TestTenantIsolation:
    def test_foreign_key_sees_only_its_own_org(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        _create_key(client, name="Org A Key")
        # org A gets a supplier via the admin session
        assert (
            client.post(
                "/api/v1/suppliers",
                json={"name": "Org A Lieferant", "email": "a@lieferant.example.com"},
            ).status_code
            == 201
        )

        _org_b_id, org_b_key = _seed_foreign_org_key(db_session_factory)

        # org B's key resolves org B's tenant - never org A's data ...
        resp = client.get("/api/v1/suppliers", headers=_bearer(org_b_key))
        assert resp.status_code == 200, resp.text
        assert resp.json()["suppliers"] == []
        # ... and a spoofed X-Org-Id cannot widen the view
        spoofed = client.get(
            "/api/v1/suppliers",
            headers={**_bearer(org_b_key), "X-Org-Id": _admin_org_id(db_session_factory)},
        )
        assert spoofed.status_code == 200
        assert spoofed.json()["suppliers"] == []

        # org A's admin does not see org B's key
        listed = client.get("/api/v1/api-keys").json()["keys"]
        assert [k["name"] for k in listed] == ["Org A Key"]

    def test_foreign_admin_cannot_touch_other_orgs_key(self, make_app, db_session_factory):
        from app.api.auth_store import hash_password
        from db.models.enums import UserRole

        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        key_id = _create_key(client)["api_key"]["id"]

        # admin of org B (own silo) + login
        with db_session_factory() as session:
            org = Organization(name="Org C", slug=f"org-c-{uuid.uuid4().hex[:8]}")
            session.add(org)
            session.flush()
            session.add(
                User(
                    id=new_id("usr"),
                    org_id=org.id,
                    email="boss@org-b.example.com",
                    full_name="Boss B",
                    role=UserRole.ADMIN,
                    password_hash=hash_password(PASSWORD),
                    auth_version=0,
                    is_active=True,
                )
            )
            session.commit()

        foreign = make_app(jwt_secret=JWT_SECRET)
        _login(foreign, "boss@org-b.example.com")
        assert foreign.delete(f"/api/v1/api-keys/{key_id}").status_code == 404
        assert foreign.post(f"/api/v1/api-keys/{key_id}/rotate").status_code == 404
        # org B's admin sees an empty key list, never org A's keys
        assert foreign.get("/api/v1/api-keys").json()["keys"] == []


# ---------------------------------------------------------------------------
# role gate (admin-only management)
# ---------------------------------------------------------------------------


class TestAdminOnly:
    def test_reviewer_cannot_manage_keys(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        _seed_reviewer(db_session_factory)

        reviewer = make_app(jwt_secret=JWT_SECRET)
        _login(reviewer, REVIEWER_EMAIL)

        resp = reviewer.post("/api/v1/api-keys", json={"name": "X"})
        assert resp.status_code == 403
        assert reviewer.get("/api/v1/api-keys").status_code == 403
        assert reviewer.delete(f"/api/v1/api-keys/{uuid.uuid4()}").status_code == 403
        assert reviewer.post(f"/api/v1/api-keys/{uuid.uuid4()}/rotate").status_code == 403

    def test_machine_key_cannot_manage_keys(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="RW", scope="read_write")

        resp = client.get("/api/v1/api-keys", headers=_bearer(created["key"]))
        # the key authenticates (403, not 401) but never reaches admin surface
        assert resp.status_code == 403
        resp = client.post(
            "/api/v1/api-keys", json={"name": "Escalation"}, headers=_bearer(created["key"])
        )
        assert resp.status_code == 403


# ---------------------------------------------------------------------------
# audit trail
# ---------------------------------------------------------------------------


class TestAudit:
    def test_key_lifecycle_is_audited(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="Audit Key", scope="read")
        key_id = created["api_key"]["id"]
        assert client.delete(f"/api/v1/api-keys/{key_id}").status_code == 204

        org_id = _admin_org_id(db_session_factory)
        with db_session_factory() as session:
            rows = session.scalars(
                select(AuditLog)
                .where(AuditLog.org_id == uuid.UUID(org_id))
                .order_by(AuditLog.created_at.asc())
            ).all()
        summaries = [r.summary for r in rows]
        assert any("api key 'Audit Key' created (scope read)" in s for s in summaries)
        assert any("api key 'Audit Key' revoked" in s for s in summaries)
        # no audit row ever carries the raw key material
        assert created["key"] not in " ".join(summaries)

    def test_machine_mutation_is_audited(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        created = _create_key(client, name="RW", scope="read_write")
        headers = _bearer(created["key"])

        resp = client.post(
            "/api/v1/suppliers",
            json={"name": "Audit Bau GmbH", "email": "audit@bau.example.com"},
            headers=headers,
        )
        assert resp.status_code == 201, resp.text

        org_id = _admin_org_id(db_session_factory)
        with db_session_factory() as session:
            rows = session.scalars(
                select(AuditLog).where(AuditLog.org_id == uuid.UUID(org_id))
            ).all()
        machine = [
            r
            for r in rows
            if r.agent_id.startswith("api-key:") and "API-Key Mutation POST" in r.summary
        ]
        assert machine, [r.summary for r in rows]
        assert machine[0].summary == "API-Key Mutation POST /api/v1/suppliers"

    def test_failed_key_request_is_not_audited(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, ADMIN_EMAIL)
        _create_key(client, name="RW", scope="read")
        headers = _bearer("certus_deadbeef_ff")

        assert (
            client.post(
                "/api/v1/suppliers",
                json={"name": "Niemand Bau", "email": "n@bau.example.com"},
                headers=headers,
            ).status_code
            == 401
        )
        org_id = _admin_org_id(db_session_factory)
        with db_session_factory() as session:
            rows = session.scalars(
                select(AuditLog).where(AuditLog.org_id == uuid.UUID(org_id))
            ).all()
        assert not any("API-Key Mutation" in r.summary for r in rows)
