"""Feature flags API + service: env kill-switch > org override > global > code default.

- ``GET /api/v1/features``: the caller's effective flags (self-describing).
- ``FlagService`` is dependency-free at read time; DB overrides need a session
  factory, everything degrades to code defaults when Postgres is absent.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from core.flags import DEFAULT_FLAGS, FlagService

from .deps import get_current_user, get_session
from .schemas_features import FeaturesResponse

router = APIRouter(prefix="/api/v1/features", tags=["features"])


def _viewer(request: Request, session: Session = Depends(get_session)):
    """The current user. Only in demo mode may a signed-out visitor pass.

    The sign-in page needs to know that this is a demo before any account
    exists. Every other instance keeps the normal 401.
    """
    try:
        return get_current_user(request, session)
    except HTTPException:
        if getattr(request.app.state, "demo_mode", False):
            return None
        raise


@router.get("", response_model=FeaturesResponse)
def list_features(
    request: Request, user=Depends(_viewer), session: Session = Depends(get_session)
) -> FeaturesResponse:
    """Effective flags for THIS viewer (org-scoped when authenticated)."""
    svc: FlagService = request.app.state.flags
    org_id = None
    if user is not None:
        org_id = str(user.org_id)
    out = {}
    for name in DEFAULT_FLAGS:
        out[name] = {
            "enabled": svc.is_enabled(name, org_id=org_id),
            "description": DEFAULT_FLAGS[name][1],
        }
        if getattr(request.app.state, "jwt_enabled", False) and user is None:
            # anonymous viewers only see public defaults, no per-org detail
            out[name].pop("description", None)
    return FeaturesResponse(
        flags=out,
        demo_mode=bool(getattr(request.app.state, "demo_mode", False)),
    )


def build_flag_service(session_factory=None) -> FlagService:
    return FlagService(session_factory=session_factory)
