"""Per-tenant API keys (M1): server-to-server integration surface.

    from app.api.routes_api_keys import create_api_keys_router
    app.include_router(create_api_keys_router(append_audit=_append_audit))

Endpoints (all under /api/v1/api-keys, ADMIN-only - key management stays
human; machine keys never satisfy require_role("admin"), see deps.py):

    POST   /api/v1/api-keys               {name, scope} -> FULL key ONCE (201)
    GET    /api/v1/api-keys               rows WITHOUT hash material
    DELETE /api/v1/api-keys/{id}          revoke (204)
    POST   /api/v1/api-keys/{id}/rotate   revoke + new key -> FULL key ONCE (201)

The visible key (``certus_<orgshort>_<32hex>``) is returned exactly once;
only its SHA-256 hash rests (core/api_keys.py). Machine callers authenticate
on ANY protected endpoint with ``Authorization: Bearer certus_...`` or
``X-API-Key: certus_...`` - resolution seam: app/api/deps.py (scope read ->
estimator, read_write -> reviewer).

Audit reuses the canonical ``_append_audit`` helper passed from create_app
(same mechanism as routes_import) - creation/revocation/rotation append
org-scoped AuditLog rows joined to the request transaction.
"""

from __future__ import annotations

import uuid as _uuid_mod
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from core.api_keys import (
    ApiKeyError,
    ApiKeyRevoked,
    generate_key,
    list_keys,
    revoke_key,
    rotate_key,
)

from .deps import get_session, get_tenant_id
from .security import require_role

__all__ = ["create_api_keys_router", "router"]


class ApiKeyCreateRequest(BaseModel):
    name: str
    scope: str = "read"


class ApiKeyView(BaseModel):
    """Wire shape - NEVER carries key_hash or any secret material."""

    id: str
    name: str
    key_prefix: str
    scope: str
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    expires_at: datetime | None


class ApiKeyCreated(BaseModel):
    key: str
    api_key: ApiKeyView


class ApiKeyListResponse(BaseModel):
    keys: list[ApiKeyView]


class ApiKeyRotated(BaseModel):
    key: str
    api_key: ApiKeyView
    revoked_id: str


def _view(row: Any) -> ApiKeyView:
    return ApiKeyView(
        id=str(row.id),
        name=row.name,
        key_prefix=row.key_prefix,
        scope=row.scope,
        created_at=row.created_at,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        expires_at=row.expires_at,
    )


def create_api_keys_router(append_audit: Any | None = None) -> APIRouter:
    """Build the API-key management router.

    Args:
        append_audit: the canonical audit helper from ``create_app``
            (org-scoped AuditLog rows, session-joined); ``None`` skips
            audit (standalone mounting).
    """
    router = APIRouter(prefix="/api/v1/api-keys", tags=["api-keys"])
    admin = require_role("admin")

    def _audit(org_id: str, *, task_id: str, summary: str, session: Session) -> None:
        if append_audit is None:
            return
        append_audit(
            org_id,
            task_id=task_id,
            summary=summary,
            event="decision",
            role="human",
            session=session,
        )

    @router.post("", response_model=ApiKeyCreated, status_code=201)
    def create_key(
        body: ApiKeyCreateRequest,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> ApiKeyCreated:
        """POST /api/v1/api-keys - issue a key; the FULL key returns once."""
        try:
            visible, row = generate_key(org_id, body.name, body.scope)
        except ApiKeyError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        # F2 (security-testing 2026-09-20): when the acting org does not exist
        # (e.g. opaque dev mode with a per-boot random default org) the FK
        # constraint used to surface as a raw 500. Reject with a typed 400 so
        # an unconfigured deployment fails loudly but cleanly.
        from sqlalchemy.exc import IntegrityError as _IntegrityError

        try:
            session.add(row)
            session.flush()
        except _IntegrityError as exc:
            session.rollback()
            raise HTTPException(
                status_code=400,
                detail=(
                    "Die aktive Organisation existiert nicht - API-Keys "
                    "benötigen eine gültige, konfigurierte Organisation."
                ),
            ) from exc
        _audit(
            org_id,
            task_id=f"api-key:{row.key_prefix}",
            summary=f"api key '{row.name}' created (scope {row.scope})",
            session=session,
        )
        return ApiKeyCreated(key=visible, api_key=_view(row))

    @router.get("", response_model=ApiKeyListResponse)
    def list_keys_endpoint(
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> ApiKeyListResponse:
        """GET /api/v1/api-keys - this org's keys (prefix only, no hashes)."""
        return ApiKeyListResponse(keys=[_view(row) for row in list_keys(session, org_id)])

    @router.delete("/{key_id}", status_code=204)
    def revoke_key_endpoint(
        key_id: str,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> None:
        """DELETE /api/v1/api-keys/{id} - revoke (404 unknown, 409 already)."""
        try:
            row = revoke_key(session, key_id, org_id)
        except ApiKeyRevoked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ApiKeyError as exc:
            # Cross-org ids are indistinguishable from unknown ids (no leak).
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _audit(
            org_id,
            task_id=f"api-key:{row.key_prefix}",
            summary=f"api key '{row.name}' revoked",
            session=session,
        )

    @router.post("/{key_id}/rotate", response_model=ApiKeyRotated, status_code=201)
    def rotate_key_endpoint(
        key_id: str,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> ApiKeyRotated:
        """POST /api/v1/api-keys/{id}/rotate - old key dies, new key issued."""
        try:
            visible, row = rotate_key(session, key_id, org_id)
        except ApiKeyRevoked as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except ApiKeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        _audit(
            org_id,
            task_id=f"api-key:{row.key_prefix}",
            summary=(f"api key '{row.name}' rotated (old key {_uuid_mod.UUID(key_id)} revoked)"),
            session=session,
        )
        return ApiKeyRotated(
            key=visible,
            api_key=_view(row),
            revoked_id=str(_uuid_mod.UUID(key_id)),
        )

    return router


#: Standalone mounting without the create_app audit closure (no audit rows).
router = create_api_keys_router()
