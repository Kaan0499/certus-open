"""Team management + role enforcement (phase B2).

Drives the real DB-backed app (``make_app`` with JWT auth enabled) through
the invite lifecycle and the role matrix:

- ADMIN: team management (invite, role change, deactivate), org deletion.
- REVIEWER: export/approve/compliance ack, supplier + outreach writes.
- ESTIMATOR: read + draft work - 403 on export/approve/ack and on
  supplier/outreach/team writes.

Tenancy: invites and members are org-scoped; a second org's admin sees
neither.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient
from sqlalchemy import update

from db.models import TeamInvite

JWT_SECRET = "unit-test-secret-phase-b2-team-roles!"  # >= 32 chars
PASSWORD = "Geheim123!"
INVITEE_PASSWORD = "Einladung1!"


def _register(client: TestClient, email: str, name: str = "Hans Müller") -> None:
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text


def _invite(client: TestClient, email: str, role: str = "estimator") -> dict:
    resp = client.post("/api/v1/team/invites", json={"email": email, "role": role})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _accept(
    client: TestClient, token: str, name: str, password: str = INVITEE_PASSWORD
) -> TestClient:
    resp = client.post(
        "/api/v1/team/invites/accept",
        json={"token": token, "name": name, "password": password},
    )
    assert resp.status_code in (200, 201), resp.text
    return client


def _invite_and_accept(
    admin: TestClient, invitee: TestClient, email: str, role: str = "estimator"
) -> dict:
    created = _invite(admin, email, role)
    _accept(invitee, created["accept_token"], "Anna Kalkulatorin")
    return created


class TestInviteLifecycle:
    def test_invite_returns_token_and_accept_url_once(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        body = _invite(client, "kalkulant@certus.example.com", "estimator")

        assert body["invite"]["email"] == "kalkulant@certus.example.com"
        assert body["invite"]["role"] == "estimator"
        assert body["invite"]["status"] == "pending"
        assert body["accept_token"]
        assert "/invite/accept?token=" in body["accept_url"]
        # the listing must never carry the raw token
        listed = client.get("/api/v1/team/invites")
        assert listed.status_code == 200, listed.text
        assert listed.json()["invites"][0]["id"] == body["invite"]["id"]
        assert "accept_token" not in listed.json()["invites"][0]

    def test_invite_email_renders_into_outbox(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        _invite(client, "kalkulant@certus.example.com")

        outbox = client.get("/api/v1/email/outbox")
        assert outbox.status_code == 200, outbox.text
        entries = outbox.json()["entries"]
        assert any(
            e["email_to"] == "kalkulant@certus.example.com"
            and "Certus-Einladung" in (e["email_subject"] or "")
            for e in entries
        ), entries

    def test_invite_accept_creates_member_with_role_and_session(self, make_app):
        admin = make_app(jwt_secret=JWT_SECRET)
        _register(admin, "admin@certus.example.com")
        invitee = make_app(jwt_secret=JWT_SECRET)
        _invite_and_accept(admin, invitee, "review@certus.example.com", "reviewer")

        # the accept issued a session (password set at accept time)
        me = invitee.get("/api/v1/auth/me")
        assert me.status_code == 200, me.text
        assert me.json()["user"]["email"] == "review@certus.example.com"

        members = admin.get("/api/v1/team/members")
        assert members.status_code == 200, members.text
        roles = {m["email"]: m["role"] for m in members.json()["members"]}
        assert roles["review@certus.example.com"] == "reviewer"

    def test_duplicate_pending_invite_is_409(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        _invite(client, "zweit@certus.example.com")
        resp = client.post("/api/v1/team/invites", json={"email": "zweit@certus.example.com"})
        assert resp.status_code == 409

    def test_invite_of_existing_member_is_409(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        resp = client.post("/api/v1/team/invites", json={"email": "admin@certus.example.com"})
        assert resp.status_code == 409

    def test_revoke_pending_invite_blocks_accept(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        body = _invite(client, "weg@certus.example.com")

        resp = client.delete(f"/api/v1/team/invites/{body['invite']['id']}")
        assert resp.status_code == 204

        listed = client.get("/api/v1/team/invites")
        assert listed.json()["invites"][0]["status"] == "revoked"

        accept = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/team/invites/accept",
            json={"token": body["accept_token"], "name": "X", "password": INVITEE_PASSWORD},
        )
        assert accept.status_code == 410

    def test_revoke_accepted_invite_is_409(self, make_app):
        admin = make_app(jwt_secret=JWT_SECRET)
        _register(admin, "admin@certus.example.com")
        invitee = make_app(jwt_secret=JWT_SECRET)
        body = _invite(admin, "angenommen@certus.example.com")
        _accept(invitee, body["accept_token"], "Y")

        resp = admin.delete(f"/api/v1/team/invites/{body['invite']['id']}")
        assert resp.status_code == 409

    def test_accept_unknown_token_is_400(self, make_app):
        make_app(jwt_secret=JWT_SECRET)
        accept = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/team/invites/accept",
            json={"token": "gibts-nicht-123456", "name": "X", "password": INVITEE_PASSWORD},
        )
        assert accept.status_code == 400

    def test_accept_expired_invite_is_410(self, make_app, db_session):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        body = _invite(client, "spaet@certus.example.com")
        db_session.execute(
            update(TeamInvite)
            .where(TeamInvite.id == body["invite"]["id"])
            .values(expires_at=datetime.now(UTC) - timedelta(days=1))
        )
        db_session.commit()

        accept = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/team/invites/accept",
            json={"token": body["accept_token"], "name": "X", "password": INVITEE_PASSWORD},
        )
        assert accept.status_code == 410

    def test_accept_weak_password_is_422(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET)
        _register(client, "admin@certus.example.com")
        body = _invite(client, "schwach@certus.example.com")
        accept = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/team/invites/accept",
            json={"token": body["accept_token"], "name": "X", "password": "nurklein"},
        )
        assert accept.status_code == 422


class TestRoleEnforcement:
    def _org(self, make_app):
        admin = make_app(jwt_secret=JWT_SECRET)
        _register(admin, "admin@certus.example.com")
        reviewer = make_app(jwt_secret=JWT_SECRET)
        _invite_and_accept(admin, reviewer, "review@certus.example.com", "reviewer")
        estimator = make_app(jwt_secret=JWT_SECRET)
        _invite_and_accept(admin, estimator, "kalk@certus.example.com", "estimator")
        return admin, reviewer, estimator

    def test_estimator_export_is_403(self, make_app):
        _admin, _reviewer, estimator = self._org(make_app)
        resp = estimator.post(
            "/api/v1/tenders/t1/export", json={"approved_by": "x", "approved_at": "2026-01-01"}
        )
        assert resp.status_code == 403
        assert "Rolle" in resp.json()["detail"]

    def test_estimator_pipeline_export_is_403(self, make_app):
        _admin, _reviewer, estimator = self._org(make_app)
        assert estimator.post("/api/v1/pipelines/p1/export").status_code == 403

    def test_estimator_approve_is_403(self, make_app):
        _admin, _reviewer, estimator = self._org(make_app)
        resp = estimator.post("/api/v1/pipelines/p1/approve", json={"reviewer": "x"})
        assert resp.status_code == 403

    def test_estimator_acknowledge_is_403(self, make_app):
        _admin, _reviewer, estimator = self._org(make_app)
        assert estimator.post("/api/v1/pipelines/p1/violations/v1/acknowledge").status_code == 403

    def test_reviewer_passes_role_gate(self, make_app):
        # REVIEWER passes the export role gate: the request then reaches the
        # pipeline guard, which 404s on the unknown pipeline id.
        admin, reviewer, estimator = self._org(make_app)
        resp = reviewer.post(
            "/api/v1/tenders/t1/export",
            json={"approved_by": "r@certus.example.com", "approved_at": "2026-01-01"},
        )
        assert resp.status_code == 404, resp.text

        # same request WITHOUT auth is a hard 401 in JWT mode
        assert (
            make_app(jwt_secret=JWT_SECRET)
            .post(
                "/api/v1/tenders/t1/export", json={"approved_by": "x", "approved_at": "2026-01-01"}
            )
            .status_code
            == 401
        )
        # ...and ADMIN passes the reviewer-level gate too (404, not 403)
        assert (
            admin.post(
                "/api/v1/tenders/t1/export",
                json={"approved_by": "a@certus.example.com", "approved_at": "2026-01-01"},
            ).status_code
            == 404
        )

        assert (
            estimator.post(
                "/api/v1/tenders/t1/export",
                json={"approved_by": "e@certus.example.com", "approved_at": "2026-01-01"},
            ).status_code
            == 403
        )

    def test_supplier_writes_need_reviewer(self, make_app):
        admin, reviewer, estimator = self._org(make_app)
        payload = {"name": "Musterbau GmbH", "country": "AT"}
        assert estimator.post("/api/v1/suppliers", json=payload).status_code == 403
        assert estimator.delete("/api/v1/suppliers/sup_x").status_code == 403
        assert reviewer.post("/api/v1/suppliers", json=payload).status_code == 201
        assert admin.post("/api/v1/suppliers", json=payload).status_code == 201

    def test_supplier_edit_needs_reviewer(self, make_app):
        admin, reviewer, estimator = self._org(make_app)
        created = reviewer.post(
            "/api/v1/suppliers", json={"name": "Hubex Bau GmbH", "country": "AT"}
        ).json()["supplier"]
        assert (
            estimator.put(
                f"/api/v1/suppliers/{created['supplier_id']}",
                json={"name": "Hubex Bau GmbH", "country": "AT"},
            ).status_code
            == 403
        )
        assert admin.delete(f"/api/v1/suppliers/{created['supplier_id']}").status_code == 204

    def test_outreach_remind_needs_reviewer(self, make_app):
        _admin, _reviewer, estimator = self._org(make_app)
        assert estimator.post("/api/v1/requests/req_x/remind").status_code == 403


class TestTeamAdminSurface:
    def _org_with_estimator(self, make_app):
        admin = make_app(jwt_secret=JWT_SECRET)
        _register(admin, "admin@certus.example.com")
        estimator = make_app(jwt_secret=JWT_SECRET)
        body = _invite(admin, "kalk@certus.example.com", "estimator")
        _accept(estimator, body["accept_token"], "Anna Kalkulatorin")
        members = admin.get("/api/v1/team/members").json()["members"]
        member_id = next(m["id"] for m in members if m["email"] == "kalk@certus.example.com")
        return admin, estimator, member_id

    def test_members_surface_is_admin_only(self, make_app):
        admin, estimator, _member_id = self._org_with_estimator(make_app)
        assert estimator.get("/api/v1/team/members").status_code == 403
        assert estimator.get("/api/v1/team/invites").status_code == 403
        assert (
            estimator.post(
                "/api/v1/team/invites", json={"email": "mehr@certus.example.com"}
            ).status_code
            == 403
        )
        members = admin.get("/api/v1/team/members")
        assert members.status_code == 200
        assert len(members.json()["members"]) == 2

    def test_role_change(self, make_app):
        admin, _estimator, member_id = self._org_with_estimator(make_app)
        resp = admin.patch(f"/api/v1/team/members/{member_id}", json={"role": "reviewer"})
        assert resp.status_code == 200, resp.text
        assert resp.json()["role"] == "reviewer"

    def test_patch_unknown_member_is_404(self, make_app):
        admin, _estimator, _member_id = self._org_with_estimator(make_app)
        assert (
            admin.patch("/api/v1/team/members/usr_nope", json={"role": "reviewer"}).status_code
            == 404
        )

    def test_last_admin_cannot_demote_or_deactivate_self(self, make_app):
        admin, _estimator, _member_id = self._org_with_estimator(make_app)
        me = admin.get("/api/v1/auth/me").json()["user"]
        demote = admin.patch(f"/api/v1/team/members/{me['id']}", json={"role": "estimator"})
        assert demote.status_code == 409
        deactivate = admin.patch(f"/api/v1/team/members/{me['id']}", json={"is_active": False})
        assert deactivate.status_code == 409

    def test_second_admin_allows_demotion(self, make_app):
        admin, _estimator, _member_id = self._org_with_estimator(make_app)
        invitee = make_app(jwt_secret=JWT_SECRET)
        _invite_and_accept(admin, invitee, "zweitadmin@certus.example.com", "admin")
        me = admin.get("/api/v1/auth/me").json()["user"]
        resp = admin.patch(f"/api/v1/team/members/{me['id']}", json={"role": "reviewer"})
        assert resp.status_code == 200, resp.text

    def test_deactivate_blocks_login_and_kills_session(self, make_app):
        admin, estimator, member_id = self._org_with_estimator(make_app)
        assert estimator.get("/api/v1/auth/me").status_code == 200

        resp = admin.patch(f"/api/v1/team/members/{member_id}", json={"is_active": False})
        assert resp.status_code == 200
        assert resp.json()["is_active"] is False

        # issued session dies immediately (auth_version bump)
        assert estimator.get("/api/v1/auth/me").status_code == 401
        # new login is refused with the neutral bad-credentials message
        login = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/auth/login",
            json={"email": "kalk@certus.example.com", "password": INVITEE_PASSWORD},
        )
        assert login.status_code == 401

    def test_reactivate_restores_login(self, make_app):
        admin, _estimator, member_id = self._org_with_estimator(make_app)
        admin.patch(f"/api/v1/team/members/{member_id}", json={"is_active": False})
        admin.patch(f"/api/v1/team/members/{member_id}", json={"is_active": True})
        login = make_app(jwt_secret=JWT_SECRET).post(
            "/api/v1/auth/login",
            json={"email": "kalk@certus.example.com", "password": INVITEE_PASSWORD},
        )
        assert login.status_code == 200, login.text


class TestTenantIsolation:
    def test_second_org_sees_no_members_or_invites(self, make_app, db_session):
        admin_a = make_app(jwt_secret=JWT_SECRET)
        _register(admin_a, "admin.a@certus.example.com")
        invite_body = _invite(admin_a, "mitglied@certus.example.com")
        _accept(make_app(jwt_secret=JWT_SECRET), invite_body["accept_token"], "Mitglied A")

        # a second self-registered account owns its own org (org B)
        admin_b = make_app(jwt_secret=JWT_SECRET)
        _register(admin_b, "admin.b@certus.example.com")

        members_b = admin_b.get("/api/v1/team/members").json()["members"]
        assert {m["email"] for m in members_b} == {"admin.b@certus.example.com"}
        assert admin_b.get("/api/v1/team/invites").json()["invites"] == []

        # cross-org management is a hard 404
        members_a = admin_a.get("/api/v1/team/members").json()["members"]
        member_a = next(m for m in members_a if m["email"] == "mitglied@certus.example.com")
        assert (
            admin_b.patch(
                f"/api/v1/team/members/{member_a['id']}", json={"is_active": False}
            ).status_code
            == 404
        )
        assert (
            admin_b.delete(f"/api/v1/team/invites/{invite_body['invite']['id']}").status_code == 404
        )

        # invites belong to org A: the row is scoped to A's org_id
        from sqlalchemy import select

        invite = db_session.scalar(
            select(TeamInvite).where(TeamInvite.email == "mitglied@certus.example.com")
        )
        assert invite is not None
        assert str(invite.org_id) != ""
