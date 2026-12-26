"""Outbound webhooks (M2): per-tenant push-event management surface.

    from app.api.routes_webhooks import create_webhooks_router
    app.include_router(create_webhooks_router(append_audit=_append_audit))

Endpoints (all under /api/v1/webhooks, ADMIN-only - management stays human,
exactly like the M1 api-keys router):

    POST   /api/v1/webhooks             {name, url, events?, enabled?}
                                        -> webhook + secret ONCE (201)
    GET    /api/v1/webhooks             rows WITHOUT the secret
    PUT    /api/v1/webhooks/{id}        update name/url/events/enabled
                                        (never the secret)
    DELETE /api/v1/webhooks/{id}        delete (204)
    POST   /api/v1/webhooks/{id}/test   test.ping probe -> delivery result
                                        (200 ok / 502 failed)

The signing secret is generated with ``secrets.token_urlsafe(32)``, shown
EXACTLY ONCE in the creation response and never returned again; at rest it
stays plaintext BY DESIGN because Certus signs WITH it (HMAC-SHA256,
core/webhooks.py). All endpoints are org-scoped via get_tenant_id (RLS
isolation, migration 0015) and admin-gated (require_role("admin")).

Audit reuses the canonical ``_append_audit`` helper passed from create_app
(same mechanism as routes_api_keys) - create/update/delete append org-scoped
AuditLog rows joined to the request transaction.
"""

from __future__ import annotations

import secrets
import uuid as _uuid_mod
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.webhooks import EVENT_TYPES, WebhookError, emit_test, validate_url

from .deps import get_session, get_tenant_id
from .security import require_role

__all__ = ["create_webhooks_router", "router"]


class WebhookCreateRequest(BaseModel):
    name: str
    url: str
    events: list[str] = []
    enabled: bool = True


class WebhookUpdateRequest(BaseModel):
    name: str | None = None
    url: str | None = None
    events: list[str] | None = None
    enabled: bool | None = None


class WebhookView(BaseModel):
    """Wire shape - NEVER carries the signing secret."""

    id: str
    name: str
    url: str
    events: list[str]
    enabled: bool
    last_delivered_at: datetime | None
    last_status: str | None
    delivery_count: int
    created_at: datetime


class WebhookCreated(BaseModel):
    secret: str
    webhook: WebhookView


class WebhookListResponse(BaseModel):
    webhooks: list[WebhookView]


class WebhookTestResult(BaseModel):
    ok: bool
    status_code: int | None
    error: str | None
    attempts: int


def _view(row: Any) -> WebhookView:
    return WebhookView(
        id=str(row.id),
        name=row.name,
        url=row.url,
        events=list(row.events or []),
        enabled=bool(row.enabled),
        last_delivered_at=row.last_delivered_at,
        last_status=row.last_status,
        delivery_count=int(row.delivery_count or 0),
        created_at=row.created_at,
    )


def _validate_events(events: list[str]) -> list[str]:
    """Event filters must be known lifecycle types (test.ping is probe-only)."""
    for event in events:
        if event not in EVENT_TYPES:
            raise WebhookError(
                f"Unbekannter Ereignistyp '{event}'. "
                f"Erlaubt: {', '.join(EVENT_TYPES)} (leere Liste = alle)."
            )
    return list(events)


def _owned_webhook(session: Session, webhook_id: str, org_id: str) -> Any:
    """The webhook row if it exists AND belongs to this org (else 404)."""
    from db.models import Webhook

    try:
        wid = _as_uuid(webhook_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Webhook wurde nicht gefunden.") from exc
    row = session.get(Webhook, wid)
    if row is None or str(row.org_id) != str(org_id):
        # Cross-org ids are indistinguishable from unknown ids (no leak).
        raise HTTPException(status_code=404, detail="Webhook wurde nicht gefunden.")
    return row


def _as_uuid(value: str) -> _uuid_mod.UUID:
    return _uuid_mod.UUID(str(value))


def create_webhooks_router(append_audit: Any | None = None) -> APIRouter:
    """Build the webhook management router.

    Args:
        append_audit: the canonical audit helper from ``create_app``
            (org-scoped AuditLog rows, session-joined); ``None`` skips
            audit (standalone mounting).
    """
    router = APIRouter(prefix="/api/v1/webhooks", tags=["webhooks"])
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

    @router.post("", response_model=WebhookCreated, status_code=201)
    def create_webhook(
        body: WebhookCreateRequest,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> WebhookCreated:
        """POST /api/v1/webhooks - register an endpoint; the secret returns once."""
        from db.models import Webhook

        clean_name = (body.name or "").strip()
        if not clean_name:
            raise HTTPException(status_code=422, detail="Name ist erforderlich.")
        if len(clean_name) > 120:
            raise HTTPException(status_code=422, detail="Name darf maximal 120 Zeichen lang sein.")
        try:
            url = validate_url(body.url)
            events = _validate_events(body.events or [])
        except WebhookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        secret = secrets.token_urlsafe(32)
        row = Webhook(
            org_id=_as_uuid(org_id),
            name=clean_name,
            url=url,
            secret=secret,
            events=events,
            enabled=bool(body.enabled),
        )
        session.add(row)
        session.flush()
        _audit(
            org_id,
            task_id=f"webhook:{row.name}"[:64],
            summary=f"webhook '{row.name}' created (url {row.url}, events {row.events or 'alle'})",
            session=session,
        )
        return WebhookCreated(secret=secret, webhook=_view(row))

    @router.get("", response_model=WebhookListResponse)
    def list_webhooks(
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> WebhookListResponse:
        """GET /api/v1/webhooks - this org's endpoints (never the secrets)."""
        from db.models import Webhook

        rows = session.scalars(
            select(Webhook)
            .where(Webhook.org_id == _as_uuid(org_id))
            .order_by(Webhook.created_at.desc())
        ).all()
        return WebhookListResponse(webhooks=[_view(row) for row in rows])

    @router.put("/{webhook_id}", response_model=WebhookView)
    def update_webhook(
        webhook_id: str,
        body: WebhookUpdateRequest,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> WebhookView:
        """PUT /api/v1/webhooks/{id} - update metadata (never the secret)."""
        row = _owned_webhook(session, webhook_id, org_id)
        try:
            if body.url is not None:
                row.url = validate_url(body.url)
            if body.events is not None:
                row.events = _validate_events(body.events)
        except WebhookError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        if body.name is not None:
            clean_name = body.name.strip()
            if not clean_name:
                raise HTTPException(status_code=422, detail="Name ist erforderlich.")
            if len(clean_name) > 120:
                raise HTTPException(
                    status_code=422, detail="Name darf maximal 120 Zeichen lang sein."
                )
            row.name = clean_name
        if body.enabled is not None:
            row.enabled = bool(body.enabled)
        session.flush()
        _audit(
            org_id,
            task_id=f"webhook:{row.name}"[:64],
            summary=f"webhook '{row.name}' updated (enabled={row.enabled}, url {row.url})",
            session=session,
        )
        return _view(row)

    @router.delete("/{webhook_id}", status_code=204)
    def delete_webhook(
        webhook_id: str,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> None:
        """DELETE /api/v1/webhooks/{id} - deregister an endpoint (404 unknown)."""
        row = _owned_webhook(session, webhook_id, org_id)
        name, url = row.name, row.url
        session.delete(row)
        session.flush()
        _audit(
            org_id,
            task_id=f"webhook:{name}"[:64],
            summary=f"webhook '{name}' deleted (url {url})",
            session=session,
        )

    @router.post("/{webhook_id}/test", response_model=WebhookTestResult)
    def test_webhook(
        webhook_id: str,
        request: Request,
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
        _user: Any | None = Depends(admin),
    ) -> WebhookTestResult:
        """POST /api/v1/webhooks/{id}/test - signed test.ping probe.

        200 on a 2xx delivery, 502 with the error when the endpoint did not
        accept the event (retries exhausted / transport failure / demo mode).
        """
        _owned_webhook(session, webhook_id, org_id)
        factory = getattr(request.app.state, "auth_session_factory", None) or getattr(
            request.app.state, "session_factory", None
        )
        result = emit_test(
            factory,
            org_id=org_id,
            webhook_id=webhook_id,
            demo_mode=bool(getattr(request.app.state, "demo_mode", False)),
        )
        if not result["ok"]:
            raise HTTPException(
                status_code=502,
                detail=result.get("error") or "Zustellung fehlgeschlagen.",
            )
        return WebhookTestResult(
            ok=result["ok"],
            status_code=result.get("status_code"),
            error=None,
            attempts=int(result.get("attempts") or 0),
        )

    return router


#: Standalone mounting without the create_app audit closure (no audit rows).
router = create_webhooks_router()
