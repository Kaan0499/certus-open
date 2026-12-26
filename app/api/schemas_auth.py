"""Auth request/response models, typed to the UI contract.

Wire shapes mirror ``AuthLoginRequest`` / ``AuthRegisterRequest`` /
``AuthUser`` / ``AuthSession`` in app/web/src/api/types.ts. Password length
is enforced at the router (German 422 detail), so ``AuthRegisterRequest``
keeps only the non-empty contract on the field.
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AuthRegisterRequest(BaseModel):
    """Body of POST /api/v1/auth/register."""

    model_config = {"extra": "forbid"}

    name: str = Field(..., min_length=1, description="Display name")
    email: str = Field(..., min_length=1, description="Login email (normalized to lowercase)")
    password: str = Field(..., min_length=1, description="Plaintext password, never stored")
    # Database-layer addition: optional tenant binding at registration time.
    # Kept OFF the AuthUser wire shape (test_api_auth pins the key set).
    org_id: str | None = Field(None, description="Organization UUID to bind this user to")
    # P1d: optional market setting for the fresh org ("at" Austria | "de"
    # Germany). Invalid values are a 422; None keeps the "at" default. Like
    # org_id this lives OFF the AuthUser wire shape.
    market: str | None = Field(
        None,
        pattern=r"^(at|de)$",
        description='Procurement market for the fresh org ("at" default, "de" Germany)',
    )


class AuthLoginRequest(BaseModel):
    """Body of POST /api/v1/auth/login."""

    model_config = {"extra": "forbid"}

    email: str = Field(..., min_length=1, description="Login email")
    password: str = Field(..., min_length=1, description="Plaintext password")


class AuthUser(BaseModel):
    """A user as seen by the client - never carries password material."""

    id: str
    name: str
    email: str
    #: org-tier role ("admin" | "reviewer" | "estimator") - gates org
    #: settings surfaces like the market switch in the UI.
    role: str = "reviewer"


class AuthSession(BaseModel):
    """Result of register/login and the payload of /auth/me."""

    user: AuthUser
