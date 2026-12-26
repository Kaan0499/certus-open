"""White-label branding API (WS-6): resolved theme tokens per tenant.

- ``GET  /api/v1/branding``          - effective tokens for THIS org
  (public-friendly: safe for the login screen, so it is NOT flag-gated).
- ``PUT  /api/v1/branding``          - admin override (flag-gated:
  white_label), sparse token merge.
"""

from __future__ import annotations

import uuid as _uuid_mod

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.branding import resolve_branding
from core.flags import FlagService
from db.models import OrgBranding

from .deps import auth_guard, get_session, get_tenant_id

router = APIRouter(prefix="/api/v1/branding", tags=["branding"])


@router.get("")
def get_branding(
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
):
    """Effective tokens (theme + overrides merged). Login-screen safe."""
    return {"org_id": str(org_id), "branding": resolve_branding(session, org_id)}


@router.put("")
def put_branding(
    body: dict,
    request: Request,
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    user=Depends(auth_guard),
):
    """Set this org's base theme + sparse token overrides."""
    flags: FlagService = request.app.state.flags
    if not flags.is_enabled("white_label", org_id=str(org_id)):
        raise HTTPException(status_code=404, detail="White-Label deaktiviert.")
    theme_name = str(body.get("theme_name", "certus"))
    tokens = body.get("tokens") or {}
    if not isinstance(tokens, dict):
        raise HTTPException(status_code=422, detail="tokens must be an object")
    row = session.scalar(
        select(OrgBranding).where(OrgBranding.org_id == _uuid_mod.UUID(str(org_id)))
    )
    if row is None:
        row = OrgBranding(org_id=_uuid_mod.UUID(str(org_id)))
        session.add(row)
    row.theme_name = theme_name
    row.tokens = {str(k): v for k, v in tokens.items()}
    session.flush()
    return {"org_id": str(org_id), "branding": resolve_branding(session, org_id)}


__all__ = ["router"]
