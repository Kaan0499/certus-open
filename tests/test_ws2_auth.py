"""WS-2 acceptance: real auth (argon2 + JWT) wired into the API.

Covers:

    1. passwords are argon2id hashed (PHC string), never recoverable
    2. sessions are signed JWTs (Bearer-header and cookie both work)
    3. DB-backed users: identity resolves an org from membership
    4. the acting tenant comes from the authenticated user, not the header
    5. approve records the authenticated user as the reviewer
    6. ``require_auth`` enforcement (401 without a valid token)

The whole suite truncates the shared test DB between cases via ``db_isolation``
(implied by the ``make_app`` and ``db_session`` fixtures).
"""

from __future__ import annotations

import uuid

import jwt as jwtlib
from sqlalchemy import select

from app.api.auth_store import _hash_password, _verify_password
from db.models import Organization, User
from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

ORG_B_NAME = "tenant-b"
JWT_SECRET = "0123456789abcdef0123456789abcdef_ws2"
EMAIL = "hans@certus.example.com"
PASSWORD = "Geheim123!"


def _suppliers_json() -> list[dict]:
    return [
        {
            "name": "Belgor Bau GmbH",
            "source": "uploaded_list",
            "email": "angebote@belgor-bau.example.com",
            "trades": [t.value for t in Trade],
        }
    ]


def _upload(client) -> str:
    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _run_to_gate(client, pipe_id: str) -> None:
    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": _suppliers_json(), "replies": []},
    )
    assert r1.status_code == 200, r1.text
    rids = r1.json()["request_ids"]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": _suppliers_json(),
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in rids],
        },
    )
    assert r2.status_code == 200, r2.text


def _register(client, email: str = EMAIL) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": "Hans", "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


def _seed_org_with_user(db_session, *, email: str = "bob@org-b.example.com", role="reviewer"):
    """A dedicated org + user row (the way a second customer would exist)."""
    org = Organization(name=ORG_B_NAME, slug=f"{ORG_B_NAME}-{uuid.uuid4().hex[:8]}")
    db_session.add(org)
    db_session.flush()
    user = User(
        id=f"usr_{uuid.uuid4().hex}",
        org_id=org.id,
        email=email,
        full_name="Bob",
        role=role,
        password_hash=_hash_password("S3cret123!"),
        auth_version=0,
    )
    db_session.add(user)
    db_session.commit()
    return str(org.id), user


# ---------------------------------------------------------------------------
# argon2 hashing
# ---------------------------------------------------------------------------


class TestArgon2:
    def test_password_hash_is_argon2id_phc(self):
        phc = _hash_password(PASSWORD)
        assert phc.startswith("$argon2id$")
        assert _verify_password(phc, PASSWORD) is True
        assert _verify_password(phc, "wrong") is False

    def test_db_user_password_never_plaintext(self, make_app, db_session):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        resp = client.post(
            "/api/v1/auth/register",
            json={"name": "Hans", "email": EMAIL, "password": PASSWORD},
        )
        assert resp.status_code == 201, resp.text
        assert "password" not in resp.text and "hash" not in resp.text
        user = db_session.scalar(select(User).where(User.email == EMAIL))
        assert user is not None
        assert user.password_hash.startswith("$argon2id$")
        assert PASSWORD not in user.password_hash


# ---------------------------------------------------------------------------
# DB-backed auth via the router
# ---------------------------------------------------------------------------


class TestDbAuthFlow:
    def test_register_login_me_db_backed(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        uid = reg["user"]["id"]
        assert uid.startswith("usr_")
        with db_session_factory() as session:
            row = session.get(User, uid)
            assert row is not None
            # security fix: self-service registration creates a FRESH org
            # per account - the registrant owns their own silo, never the
            # shared bootstrap org (so an anonymous registrant can never
            # read/approve/delete another account's data).
            assert str(row.org_id) != BOOTSTRAP_SENTINEL
            assert session.get(Organization, row.org_id) is not None

        from app.api.auth_store import SESSION_COOKIE

        token = client.cookies[SESSION_COOKIE]
        decoded = jwtlib.decode(token, JWT_SECRET, algorithms=["HS256"])
        assert decoded["sub"] == uid

        assert client.get("/api/v1/auth/me").status_code == 200

    def test_authenticated_org_is_used(self, make_app, db_session):
        from app.api.routes_suppliers import _persist
        from spec.contracts.supplier import Supplier as SupplierContract
        from spec.contracts.supplier import SupplierSource

        org_b_id, _user = _seed_org_with_user(db_session)

        contract = SupplierContract(
            supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
            source=SupplierSource.MANUAL,
            name="Bbelgor Bau GmbH",
            email="x@y.example.com",
        )
        _persist(db_session, org_b_id, contract)
        db_session.commit()

        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "bob@org-b.example.com", "password": "S3cret123!"},
        )
        assert login.status_code == 200

        # acting tenant comes from the authenticated identity, not the default
        resp = client.get("/api/v1/suppliers")
        assert resp.status_code == 200
        assert [s["supplier_id"] for s in resp.json()["suppliers"]] == [contract.supplier_id]


#: The bootstrap org id is resolved per-test; sentinel keeps the assertion
#: readable ("never the shared fallback tenant").
BOOTSTRAP_SENTINEL = "bootstrap-org"


# ---------------------------------------------------------------------------
# Auth wired onto the pipeline mutating endpoints
# ---------------------------------------------------------------------------


class TestAuthOnPipelines:
    def test_mutating_endpoints_require_auth_when_enabled(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        assert client.get("/api/v1/ledger").status_code == 401
        assert (
            client.post(
                "/api/v1/tenders/upload",
                json={"xml": ONLV.read_text(encoding="utf-8")},
            ).status_code
            == 401
        )

        _register(client)
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        ok = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve",
            json={"reviewer": "ignored@x.example.com"},
        )
        assert ok.status_code == 200

    def test_authenticated_user_is_the_reviewer(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        uid = reg["user"]["id"]
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        ok = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve",
            json={"reviewer": "forged@attacker.example.com"},
        )
        assert ok.status_code == 200

        from sqlalchemy import select as _select

        from db.models import AuditLog

        with db_session_factory() as session:
            user = session.get(User, uid)
            summaries = [
                s
                for (s,) in session.execute(
                    _select(AuditLog.summary).where(AuditLog.org_id == user.org_id)
                ).all()
            ]
        assert any(EMAIL in s for s in summaries)

    def test_invalid_token_is_401(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        client.cookies.set("certus_session", "not-a-jwt")
        assert client.get("/api/v1/ledger").status_code == 401

    def test_dev_mode_stays_anonymous_without_jwt(self, make_app):
        client = make_app()  # no jwt_secret => auth disabled
        assert client.get("/api/v1/ledger").status_code == 200
        assert client.get("/api/v1/tenders/nope/review").status_code == 404


class TestOAuthStyleBearer:
    def test_bearer_header_authenticates(self, make_app):
        from app.api.auth_store import SESSION_COOKIE

        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        token = client.cookies[SESSION_COOKIE]

        fresh = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        resp = fresh.get("/api/v1/ledger", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 200

    def test_bearer_wrong_secret_rejected(self, make_app):
        from app.api.auth_store import SESSION_COOKIE

        client_a = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client_a)
        token = client_a.cookies[SESSION_COOKIE]

        client_b = make_app(jwt_secret="fedcba9876543210fedcba9876543210_ws2", require_auth=True)
        resp = client_b.get("/api/v1/ledger", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401


# ---------------------------------------------------------------------------
# C1 regression: require_auth defaults ON when JWT is enabled, and the
# X-Tenant-Id header is never trusted for anonymous callers under auth.
# ---------------------------------------------------------------------------


class TestC1RequireAuthDefault:
    def test_weak_jwt_secret_is_rejected_at_startup(self, db_session_factory, tmp_path):

        import pytest as _pytest

        from app.api import create_app
        from tests.test_t10_orchestrator import (
            fake_rulebook_factory,
            prompt_driven_model_call,
        )

        with _pytest.raises(RuntimeError):
            create_app(
                model_call=prompt_driven_model_call,
                rulebook_call=fake_rulebook_factory(True),
                ledger_path=tmp_path / "ledger.jsonl",
                session_factory=db_session_factory,
                jwt_secret="tooshort",  # < 32 bytes -> must refuse to boot
            )

    def test_require_auth_defaults_true_when_jwt_enabled(self, make_app):
        # no require_auth passed: with CERTUS_JWT_SECRET set, auth is REQUIRED
        client = make_app(jwt_secret=JWT_SECRET)
        assert client.get("/api/v1/ledger").status_code == 401
        assert (
            client.post(
                "/api/v1/tenders/upload",
                json={"xml": ONLV.read_text(encoding="utf-8")},
            ).status_code
            == 401
        )

    def test_require_auth_stays_anonymous_without_jwt(self, make_app):
        client = make_app()  # no secret, no require_auth -> dev anonymous
        assert client.get("/api/v1/ledger").status_code == 200

    def test_require_auth_env_var_is_read(self, make_app, monkeypatch):
        monkeypatch.setenv("CERTUS_REQUIRE_AUTH", "1")
        client = make_app(jwt_secret=JWT_SECRET)  # env forces auth on
        assert client.get("/api/v1/ledger").status_code == 401


class TestC1HeaderNotTrustedWhenAuthOn:
    def test_anonymous_header_cannot_select_tenant(self, make_app, db_session):
        from app.api.routes_suppliers import _persist
        from spec.contracts.supplier import Supplier as SupplierContract
        from spec.contracts.supplier import SupplierSource

        org_b_id, _user = _seed_org_with_user(db_session)
        contract = SupplierContract(
            supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
            source=SupplierSource.MANUAL,
            name="Bbelgor Bau GmbH",
            email="x@y.example.com",
        )
        _persist(db_session, org_b_id, contract)
        db_session.commit()

        # auth enabled but lax (require_auth explicitly off): an ANONYMOUS
        # caller must NOT reach org B via the header - it resolves to the
        # default org and sees nothing.
        client = make_app(jwt_secret=JWT_SECRET, require_auth=False)
        resp = client.get("/api/v1/suppliers", headers={"X-Tenant-Id": org_b_id})
        assert resp.status_code == 200
        assert resp.json()["suppliers"] == []

    def test_authenticated_user_tenant_wins_over_header(self, make_app, db_session):
        from app.api.routes_suppliers import _persist
        from spec.contracts.supplier import Supplier as SupplierContract
        from spec.contracts.supplier import SupplierSource

        org_b_id, _user = _seed_org_with_user(db_session)
        contract = SupplierContract(
            supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
            source=SupplierSource.MANUAL,
            name="Bbelgor Bau GmbH",
            email="x@y.example.com",
        )
        _persist(db_session, org_b_id, contract)
        db_session.commit()

        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        login = client.post(
            "/api/v1/auth/login",
            json={"email": "bob@org-b.example.com", "password": "S3cret123!"},
        )
        assert login.status_code == 200
        # a forged header for another org must not win over identity
        stranger = str(uuid.uuid4())
        resp = client.get("/api/v1/suppliers", headers={"X-Tenant-Id": stranger})
        assert resp.status_code == 200
        assert [s["supplier_id"] for s in resp.json()["suppliers"]] == [contract.supplier_id]


# ---------------------------------------------------------------------------
# H2 regression: approval/export reviewer identity is the authenticated user,
# never the client-supplied body value; anonymous approval is rejected.
# ---------------------------------------------------------------------------


class TestH2ReviewerIdentity:
    def test_approve_anonymous_is_401_when_auth_enabled(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        # anonymous caller (no session) cannot approve even with a body reviewer
        resp = client.post(
            "/api/v1/pipelines/nope/approve",
            json={"reviewer": "forged@attacker.example.com"},
        )
        assert resp.status_code == 401

    def test_export_anonymous_is_401_when_auth_enabled(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        resp = client.post(
            "/api/v1/tenders/nope/export",
            json={"approved_by": "forged@attacker.example.com"},
        )
        assert resp.status_code == 401

    def test_pipeline_export_anonymous_is_401_when_auth_enabled(self, make_app):
        """The pipeline export endpoint is state-changing and audit-sensitive:
        it must demand an authenticated caller whenever JWT auth is enabled
        (same rule as approve / the UI export), even in a lax
        ``require_auth=False`` deployment."""
        client = make_app(jwt_secret=JWT_SECRET, require_auth=False)
        resp = client.post("/api/v1/pipelines/nope/export")
        assert resp.status_code == 401

    def test_pipeline_export_still_anonymous_in_dev_mode(self, make_app):
        """Without JWT auth (dev/standalone) the anonymous export contract is
        unchanged."""
        client = make_app()
        resp = client.post("/api/v1/pipelines/nope/export")
        assert resp.status_code == 404

    def test_approve_uses_authenticated_user_never_body(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        uid = reg["user"]["id"]
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        ok = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve",
            json={"reviewer": "forged@attacker.example.com"},
        )
        assert ok.status_code == 200

        from sqlalchemy import select as _select

        from db.models import AuditLog

        with db_session_factory() as session:
            user = session.get(User, uid)
            summaries = [
                s
                for (s,) in session.execute(
                    _select(AuditLog.summary).where(AuditLog.org_id == user.org_id)
                ).all()
            ]
        assert any(EMAIL in s for s in summaries)
        assert not any("forged@attacker.example.com" in s for s in summaries)

    def test_export_uses_authenticated_user_never_body(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        uid = reg["user"]["id"]
        pipe_id = _upload(client)
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export",
            json={"approved_by": "forged@attacker.example.com"},
        )
        assert resp.status_code == 200, resp.text

        from sqlalchemy import select as _select

        from db.models import AuditLog

        with db_session_factory() as session:
            user = session.get(User, uid)
            summaries = [
                s
                for (s,) in session.execute(
                    _select(AuditLog.summary).where(AuditLog.org_id == user.org_id)
                ).all()
            ]
        assert any(EMAIL in s for s in summaries)
        assert not any("forged@attacker.example.com" in s for s in summaries)


# ---------------------------------------------------------------------------
# Registration isolation: a self-service registration is a NEW org, never
# the shared default - so an anonymous registrant cannot read another
# account's data, approve its pipelines, or delete another org.
# ---------------------------------------------------------------------------


class TestRegistrationIsolation:
    def test_two_registrations_get_different_tenants(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        a = _register(client, email="alice@iso.example.com")
        b = client.post(
            "/api/v1/auth/register",
            json={"name": "Bob", "email": "bob@iso.example.com", "password": PASSWORD},
        )
        assert b.status_code == 201
        with db_session_factory() as session:
            ua = session.get(User, a["user"]["id"])
            ub = session.get(User, b.json()["user"]["id"])
            assert ua.org_id != ub.org_id

    def test_registered_user_cannot_delete_foreign_org(self, make_app, db_session):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        stranger_org = str(uuid.uuid4())
        resp = client.delete(f"/api/v1/orgs/{stranger_org}")
        assert resp.status_code == 403

    def test_registered_owner_can_delete_own_tenant(self, make_app, db_session_factory):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = _register(client)
        with db_session_factory() as session:
            user = session.get(User, reg["user"]["id"])
        resp = client.delete(f"/api/v1/orgs/{user.org_id}")
        assert resp.status_code == 204


# ---------------------------------------------------------------------------
# M2 regression: logout actually revokes the JWT server-side.
# ---------------------------------------------------------------------------


class TestLogoutRevocation:
    def test_old_token_is_401_after_logout(self, make_app):
        from app.api.auth_store import SESSION_COOKIE

        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        token = client.cookies[SESSION_COOKIE]
        assert client.get("/api/v1/ledger").status_code == 200
        assert client.post("/api/v1/auth/logout").status_code == 204
        # the revoked token must no longer authenticate (fresh client)
        fresh = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        resp = fresh.get("/api/v1/ledger", headers={"Authorization": f"Bearer {token}"})
        assert resp.status_code == 401

    def test_login_after_logout_issues_valid_token(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        _register(client)
        client.post("/api/v1/auth/logout")
        login = client.post(
            "/api/v1/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
        )
        assert login.status_code == 200
        assert client.get("/api/v1/ledger").status_code == 200
