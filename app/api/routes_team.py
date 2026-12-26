"""Team management router (Phase B2: multi-seat teams with roles).

    from app.api.routes_team import create_team_router
    app.include_router(create_team_router(auth_store=auth_store))

Endpoints (all under /api/v1/team, member surface ADMIN-only):

    GET    /api/v1/team/members             ADMIN  members with roles
    PATCH  /api/v1/team/members/{user_id}   ADMIN  role change / deactivate
    POST   /api/v1/team/invites             ADMIN  create invite + outbox email
    GET    /api/v1/team/invites             ADMIN  list invites
    DELETE /api/v1/team/invites/{invite_id} ADMIN  revoke a pending invite
    POST   /api/v1/team/invites/accept      PUBLIC  (token-gated) accept

MEMBERSHIP MODEL (deliberate, Phase B2): the user row itself IS the
membership (``users.org_id`` + ``users.role``, exactly one org per user -
see db/models/user.py). Invites materialize into a user row on accept:

- unknown email  -> new user with the invited role (password set here);
- known email, already a member of THIS org -> invite marked accepted,
  the existing account logs in normally;
- known email, member of ANOTHER org -> 409 (the current schema has no
  multi-org memberships; honest conflict instead of a fake join).

The invite email renders through the shared outbox (core.email; DryRun by
default) with a one-time accept link. The raw token is returned exactly
once and stored only as sha256 hash.
"""

from __future__ import annotations

import hashlib
import logging
import os
import secrets
import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.email.service import EmailService
from db.models import Organization, TeamInvite, User
from db.models.enums import UserRole
from spec.contracts.base import new_id, utc_now

from .auth_store import SESSION_COOKIE, AuthStore, hash_password, session_cookie_secure
from .deps import get_session, get_tenant_id
from .routes_auth import validate_password_or_422
from .schemas_team import (
    TeamInviteAcceptRequest,
    TeamInviteAcceptResult,
    TeamInviteCreated,
    TeamInviteCreateRequest,
    TeamInvitesResponse,
    TeamInviteView,
    TeamMemberPatchRequest,
    TeamMembersResponse,
    TeamMemberView,
)
from .security import require_role

_logger = logging.getLogger(__name__)

#: Invites expire after this many days (accept endpoint enforces 410).
INVITE_TTL_DAYS = 7

#: German role labels for the invite email body.
_ROLE_LABELS_DE: dict[UserRole, str] = {
    UserRole.ADMIN: "Administrator",
    UserRole.REVIEWER: "Reviewer",
    UserRole.ESTIMATOR: "Kalkulator",
}


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _invite_view(invite: TeamInvite) -> TeamInviteView:
    return TeamInviteView(
        id=invite.id,
        email=invite.email,
        role=invite.role,
        status=invite.status,
        invited_by=invite.invited_by,
        created_at=invite.created_at,
        expires_at=invite.expires_at,
        accepted_at=invite.accepted_at,
    )


def _member_view(member: User) -> TeamMemberView:
    return TeamMemberView(
        id=member.id,
        name=member.full_name or "",
        email=member.email,
        role=member.role,
        is_active=bool(member.is_active),
        created_at=member.created_at,
    )


def _count_other_active_admins(session: Session, org_id: uuid.UUID, exclude_user_id: str) -> int:
    """Active ADMINs of the org minus the excluded user (last-admin guard)."""
    others = session.scalars(
        select(User).where(User.org_id == org_id, User.role == UserRole.ADMIN)
    ).all()
    return sum(1 for u in others if u.is_active and u.id != exclude_user_id)


def _invite_email_body(org_name: str, role: UserRole, accept_url: str) -> tuple[str, str]:
    """Render the invite email (subject, body) from the shared catalogue."""
    from core.i18n import render_email_template

    mail = render_email_template(
        "invite",
        "de",
        org=org_name,
        role=_ROLE_LABELS_DE[role],
        link=accept_url,
    )
    return mail["subject"], mail["body"]


def create_team_router(auth_store: AuthStore | None = None) -> APIRouter:
    """Build the team router.

    Args:
        auth_store: the shared AuthStore (session issuance on invite
            accept); defaults to a store on CERTUS_DATABASE_URL.
    """
    if auth_store is None:
        from core.persistence.config import session_factory as _sf

        auth_store = AuthStore(_sf())
    router = APIRouter(prefix="/api/v1/team", tags=["team"])
    admin = require_role("admin")

    def _set_session_cookie(response: Response, token: str, request: Request | None = None) -> bool:
        # Same posture as routes_auth: Secure follows the ACTUAL request
        # transport (X-Forwarded-Proto/scheme, or CERTUS_COOKIE_SECURE), not
        # CERTUS_ENV — forcing it on plain HTTP bricked login (2026-12-20).
        secure = session_cookie_secure(request)
        response.set_cookie(
            SESSION_COOKIE,
            token,
            httponly=True,
            samesite="lax",
            secure=secure,
            path="/",
        )
        return secure

    @router.get("/members", response_model=TeamMembersResponse)
    def list_members(
        _user: Any | None = Depends(admin),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> TeamMembersResponse:
        """GET /api/v1/team/members - this org's members with roles."""
        rows = session.scalars(
            select(User).where(User.org_id == uuid.UUID(org_id)).order_by(User.created_at.asc())
        ).all()
        return TeamMembersResponse(members=[_member_view(m) for m in rows])

    @router.patch("/members/{user_id}", response_model=TeamMemberView)
    def patch_member(
        user_id: str,
        body: TeamMemberPatchRequest,
        _user: Any | None = Depends(admin),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> TeamMemberView:
        """PATCH /api/v1/team/members/{user_id} - role change or deactivate.

        Last-admin protection: the final active ADMIN of an org can be
        neither demoted nor deactivated (409) - an org without an ADMIN
        could never manage its team again.
        """
        member = session.get(User, user_id)
        if member is None or member.org_id != uuid.UUID(org_id):
            raise HTTPException(
                status_code=404,
                detail=f"Mitglied {user_id!r} nicht gefunden",
            )
        role_change = body.role is not None and body.role is not member.role
        demotes_or_disables = (role_change and body.role is not UserRole.ADMIN) or (
            body.is_active is False and member.is_active
        )
        if demotes_or_disables and member.role is UserRole.ADMIN:
            others = _count_other_active_admins(session, uuid.UUID(org_id), member.id)
            if others == 0:
                raise HTTPException(
                    status_code=409,
                    detail=("Der letzte Admin kann nicht heruntergestuft oder deaktiviert werden."),
                )
        if body.role is not None:
            member.role = body.role
        if body.is_active is not None:
            was_active = member.is_active
            member.is_active = body.is_active
            if was_active and not body.is_active:
                # Deactivation kills issued sessions immediately (M2 lever).
                member.auth_version = int(member.auth_version) + 1
        session.flush()
        return _member_view(member)

    @router.post("/invites", response_model=TeamInviteCreated, status_code=201)
    def create_invite(
        body: TeamInviteCreateRequest,
        user: Any | None = Depends(admin),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> TeamInviteCreated:
        """POST /api/v1/team/invites - invite an email with a role (201).

        Renders the invite email into the outbox (DryRun by default) and
        returns the one-time accept token exactly once.
        """
        org_uuid = uuid.UUID(org_id)
        email = body.email
        existing_member = session.scalar(select(User).where(User.email == email))
        if existing_member is not None and existing_member.org_id == org_uuid:
            raise HTTPException(
                status_code=409,
                detail=f"{email} ist bereits Mitglied dieser Organisation.",
            )
        pending = session.scalar(
            select(TeamInvite).where(
                TeamInvite.org_id == org_uuid,
                TeamInvite.email == email,
                TeamInvite.status == "pending",
            )
        )
        if pending is not None:
            raise HTTPException(
                status_code=409,
                detail=f"Für {email} liegt bereits eine ausstehende Einladung vor.",
            )
        raw_token = secrets.token_urlsafe(32)
        expires_at = utc_now() + timedelta(days=INVITE_TTL_DAYS)
        invite = TeamInvite(
            id=new_id("inv"),
            org_id=org_uuid,
            email=email,
            role=body.role,
            token_hash=_hash_token(raw_token),
            status="pending",
            invited_by=getattr(user, "id", None),
            expires_at=expires_at,
        )
        session.add(invite)
        session.flush()

        # Invite email through the shared outbox; dispatch stays gated by
        # the existing transport configuration (DryRun default).
        org = session.get(Organization, org_uuid)
        org_name = org.name if org is not None else "Certus"
        subject, mail_body = _invite_email_body(org_name, body.role, _accept_url(raw_token))
        try:
            email_service = EmailService()
            email_service.enqueue(
                session,
                to=email,
                subject=subject,
                body=mail_body,
                meta={"kind": "team_invite", "invite_id": invite.id},
                dedup_key=f"team-invite:{invite.id}",
                org_id=org_id,
            )
        except Exception:
            _logger.warning("Invite email enqueue failed for %s", email, exc_info=True)
        return TeamInviteCreated(
            invite=_invite_view(invite),
            accept_token=raw_token,
            accept_url=_accept_url(raw_token),
        )

    @router.get("/invites", response_model=TeamInvitesResponse)
    def list_invites(
        _user: Any | None = Depends(admin),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> TeamInvitesResponse:
        """GET /api/v1/team/invites - this org's invites, newest first."""
        rows = session.scalars(
            select(TeamInvite)
            .where(TeamInvite.org_id == uuid.UUID(org_id))
            .order_by(TeamInvite.created_at.desc())
        ).all()
        return TeamInvitesResponse(invites=[_invite_view(i) for i in rows])

    @router.delete("/invites/{invite_id}", status_code=204)
    def revoke_invite(
        invite_id: str,
        _user: Any | None = Depends(admin),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> None:
        """DELETE /api/v1/team/invites/{id} - revoke a pending invite."""
        invite = session.get(TeamInvite, invite_id)
        if invite is None or invite.org_id != uuid.UUID(org_id):
            raise HTTPException(
                status_code=404,
                detail=f"Einladung {invite_id!r} nicht gefunden",
            )
        if invite.status != "pending":
            raise HTTPException(
                status_code=409,
                detail="Nur ausstehende Einladungen können widerrufen werden.",
            )
        invite.status = "revoked"

    @router.post("/invites/accept", response_model=TeamInviteAcceptResult)
    def accept_invite(
        body: TeamInviteAcceptRequest,
        response: Response,
        request: Request,
        session: Session = Depends(get_session),
    ) -> TeamInviteAcceptResult:
        """POST /api/v1/team/invites/accept - public with the one-time token.

        400 unknown/invalid token, 410 expired/revoked/already accepted,
        409 when the email belongs to a user of a DIFFERENT org. On a fresh
        account the password is set here and a session is issued (201).
        """
        raw = body.token.strip()
        invite = session.scalar(select(TeamInvite).where(TeamInvite.token_hash == _hash_token(raw)))
        if invite is None or invite.status == "revoked":
            raise HTTPException(
                status_code=400 if invite is None else 410,
                detail="Diese Einladung ist ungültig oder wurde zurückgezogen.",
            )
        if invite.status == "accepted":
            raise HTTPException(status_code=410, detail="Diese Einladung wurde bereits benutzt.")
        if invite.expires_at < utc_now():
            raise HTTPException(status_code=410, detail="Diese Einladung ist abgelaufen.")
        validate_password_or_422(body.password)

        org_uuid = invite.org_id
        existing = session.scalar(select(User).where(User.email == invite.email))
        if existing is not None and existing.org_id != org_uuid:
            raise HTTPException(
                status_code=409,
                detail=("Dieser Account gehört bereits zu einer anderen Organisation."),
            )
        if existing is not None:
            # Org join by invite for an EXISTING member of this org: mark
            # accepted, no password change, existing account logs in.
            invite.status = "accepted"
            invite.accepted_at = utc_now()
            return TeamInviteAcceptResult(
                status="already_member",
                user={"id": existing.id, "name": existing.full_name or "", "email": existing.email},
            )

        # New user: the password is set HERE (no email round-trip of secrets).
        # The tenant GUC must be the invitee's org for the RLS WITH CHECK
        # (mirrors AuthStore.register; SQLite has no set_config - skip).
        if session.bind is not None and session.bind.dialect.name == "postgresql":
            session.execute(
                text("SELECT set_config('app.tenant_id', :t, true)"),
                {"t": str(org_uuid)},
            )
        member = User(
            id=new_id("usr"),
            org_id=org_uuid,
            email=invite.email,
            full_name=(body.name or "").strip() or invite.email.split("@")[0],
            role=invite.role,
            password_hash=hash_password(body.password),
            auth_version=0,
            is_active=True,
        )
        session.add(member)
        invite.status = "accepted"
        invite.accepted_at = utc_now()
        session.commit()
        # Session issuance AFTER commit: create_session reads the user row
        # through the auth store's own session factory.
        token = auth_store.create_session(member.id)
        _set_session_cookie(response, token, request)
        return TeamInviteAcceptResult(
            status="accepted",
            user={"id": member.id, "name": member.full_name or "", "email": member.email},
        )

    return router


def _accept_url(raw_token: str) -> str:
    """The public accept URL embedded in the invite email + POST response."""
    base = os.environ.get("CERTUS_APP_BASE_URL", "http://localhost:5173").rstrip("/")
    return f"{base}/invite/accept?token={raw_token}"
