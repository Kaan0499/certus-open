"""Team management (Phase B2) request/response models.

Wire shapes mirror ``app/web/src/api/types.ts`` (TeamMember / TeamInvite /
...). Roles travel as the ``UserRole`` VALUES ("admin" | "reviewer" |
"estimator") - the same strings the DB enum stores.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

from db.models.enums import UserRole


class TeamMemberView(BaseModel):
    """One member of this org (GET /api/v1/team/members)."""

    id: str
    name: str
    email: str
    role: UserRole
    is_active: bool
    created_at: datetime


class TeamMembersResponse(BaseModel):
    members: list[TeamMemberView] = Field(default_factory=list)


class TeamMemberPatchRequest(BaseModel):
    """Body of PATCH /api/v1/team/members/{user_id}: role and/or is_active."""

    model_config = {"extra": "forbid"}

    role: UserRole | None = None
    is_active: bool | None = None


class TeamInviteCreateRequest(BaseModel):
    """Body of POST /api/v1/team/invites."""

    model_config = {"extra": "forbid"}

    email: str = Field(..., min_length=3, max_length=254)
    role: UserRole = UserRole.ESTIMATOR

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class TeamInviteView(BaseModel):
    """One invite as listed for the org's ADMIN (never carries the token)."""

    id: str
    email: str
    role: UserRole
    status: str
    invited_by: str | None = None
    created_at: datetime
    expires_at: datetime
    accepted_at: datetime | None = None


class TeamInvitesResponse(BaseModel):
    invites: list[TeamInviteView] = Field(default_factory=list)


class TeamInviteCreated(BaseModel):
    """Response of POST /api/v1/team/invites (201).

    ``accept_token`` is returned EXACTLY ONCE (it is stored hashed); with
    the default DryRun email transport the ADMIN copies ``accept_url``
    directly to the invitee.
    """

    invite: TeamInviteView
    accept_token: str
    accept_url: str


class TeamInviteAcceptRequest(BaseModel):
    """Body of POST /api/v1/team/invites/accept (public, token-gated)."""

    model_config = {"extra": "forbid"}

    token: str = Field(..., min_length=8)
    name: str | None = Field(None, max_length=200)
    password: str = Field(..., min_length=1)


class TeamInviteAcceptResult(BaseModel):
    """Response of POST /api/v1/team/invites/accept.

    ``accepted``: a fresh user was created (and a session issued).
    ``already_member``: the email is already a member of this org; the
    invite is marked accepted and the existing account logs in normally.
    """

    status: str
    user: dict | None = None
