"""Outreach router over the persisted pipeline store (T04 machinery).

    from app.api.routes_outreach import create_outreach_router
    app.include_router(create_outreach_router())

Every request resolves the acting org via ``get_tenant_id`` and reads the
org's pipelines from Postgres (``db.models.PipelineRun`` ``state_data`` JSONB
is the source of truth, rehydrated with ``pipeline_store.restore_state``).
Reminders go through the T04 ``Outbox`` (pipeline.outbox when reachable,
otherwise a fresh outbox rebuilt from ``pipeline.requests``) - never
reimplemented here. A reminder mutates the outbox, which is persisted back to
the ``outbox_entries`` table through the request's session (committed by
``get_session``).

EMAIL TRANSPORT:
    The email transport layer (``core.email``) is wired into this router.
    Outbox entries created by the email service carry state=queued and
    are dispatched via POST /api/v1/outbound/dispatch. Reminders can
    optionally enqueue an email when EMAIL_PROVIDER is configured and
    CERTUS_EMAIL_REMINDERS=1.
"""

from __future__ import annotations

import logging
import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.orchestration import Pipeline
from core.persistence.outbox_store import load_outbox, persist_outbox
from core.persistence.pipeline_store import restore_state
from db.models import OutboxEntryRow, PipelineRun
from spec.contracts.base import utc_now
from spec.contracts.supplier import PriceRequest

from .demo import DEMO_GATE_MESSAGE, is_demo
from .deps import get_session, get_tenant_id
from .schemas_outreach import (
    OutboxEntryView,
    OutboxOverviewResponse,
    OutreachOverviewResponse,
    PriceRequestView,
    ReminderResult,
)
from .security import require_role

_logger = logging.getLogger(__name__)

#: Environment var that gates reminder email dispatch.
_CERTUS_EMAIL_REMINDERS = "CERTUS_EMAIL_REMINDERS"

#: Environment var that gates outbound dispatch.
_CERTUS_EMAIL_DISPATCH = "CERTUS_EMAIL_DISPATCH"


def _email_service():
    """Return an EmailService instance, or None when not importable."""
    try:
        from core.email.service import EmailService

        return EmailService()
    except Exception:  # noqa: BLE001 - import failure should not break the router
        return None


def _dispatch_gate_open() -> bool:
    """Read-only mirror of the dispatch HARD GATE (observability only).

    True exactly when POST /api/v1/outbound/dispatch would attempt a send
    right now: CERTUS_EMAIL_DISPATCH set AND a real transport configured.
    The dispatch endpoint remains the only mutation path and re-checks both
    conditions itself - this helper never opens anything.
    """
    dispatch_flag = os.environ.get(_CERTUS_EMAIL_DISPATCH, "0").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }
    if not dispatch_flag:
        return False
    email_svc = _email_service()
    return email_svc is not None and email_svc.is_configured()


def _outbox_for(pipeline: Pipeline) -> object:
    """Return the pipeline's outbox, rebuilding it from the requests if lost."""
    if pipeline.outbox is not None:
        return pipeline.outbox
    from domains.construction.outreach import Outbox, OutboxEntry

    outbox = Outbox()
    for request in pipeline.requests:
        outbox.add(
            OutboxEntry(
                request=request,
                rendered_subject=request.subject or "",
                rendered_body=request.body_preview or "",
            )
        )
    pipeline.outbox = outbox
    return outbox


def _try_render(pipeline: Pipeline, request: PriceRequest) -> tuple[str, str] | None:
    """Best-effort re-render of the outreach email from pipeline artifacts."""
    try:
        from domains.construction.outreach import render_price_request_email

        supplier = next(
            (s for s in pipeline.suppliers if s.supplier_id == request.supplier_id),
            None,
        )
        package = next(
            (p for p in pipeline.package_set.packages if p.package_id == request.package_id),
            None,
        )
        if supplier is None or package is None or pipeline.tender is None:
            return None
        return render_price_request_email(
            supplier=supplier,
            package=package,
            request=request,
            tender_title=pipeline.tender.title,
        )
    except Exception:  # noqa: BLE001 - the view degrades to null, never 500s
        return None


def _to_view(pipeline: Pipeline, request: PriceRequest) -> PriceRequestView:
    """Map a PriceRequest (+ rendered email) to the frontend view shape.

    The T04 delivery state lives on the OutboxEntry (dispatch_request only
    transitions the entry, never the PriceRequest), so status/sent_at resolve
    from the outbox when the pipeline keeps it reachable, and fall back to
    the request fields otherwise.
    """
    status = request.status.value
    sent_at = request.sent_at
    if pipeline.outbox is not None:
        try:
            entry = pipeline.outbox.get_by_request_id(request.request_id)
            status = entry.status.value
            sent_at = entry.dispatched_at or request.sent_at
        except KeyError:
            pass
    subject = request.subject
    body_preview = request.body_preview
    if subject is None or body_preview is None:
        rendered = _try_render(pipeline, request)
        if rendered is not None:
            subject, body_preview = rendered
    return PriceRequestView(
        request_id=request.request_id,
        tender_id=request.tender_id,
        package_id=request.package_id,
        supplier_id=request.supplier_id,
        channel=request.channel.value,
        status=status,
        created_at=request.created_at.isoformat(),
        sent_at=sent_at.isoformat() if sent_at else None,
        due_at=request.due_at.isoformat() if request.due_at else None,
        subject=subject,
        body_preview=body_preview,
        disclosed_positions=list(request.disclosed_positions),
    )


def _pipelines(session: Session, org_id: str) -> list[Pipeline]:
    """Every persisted pipeline for an org (read-only load, no adapters)."""
    rows = session.scalars(select(PipelineRun).where(PipelineRun.org_id == org_id)).all()
    org_uuid = uuid.UUID(str(org_id))
    pipelines: list[Pipeline] = []
    for row in rows:
        state = row.state_data
        if not state:
            continue
        pipeline = Pipeline(
            pipeline_id=state.get("pipeline_id") or str(row.id),
            ledger_path=Path("tasks") / "ledger.jsonl",
        )
        restore_state(state, pipeline)
        # T04 delivery state is durable (outbox_entries): rehydrate it; fall
        # back to rebuilding from requests when nothing was ever dispatched.
        pipeline.outbox = load_outbox(
            session, org_id=str(org_uuid), pipeline_id=pipeline.pipeline_id
        ) or _rebuild_outbox(pipeline)
        pipelines.append(pipeline)
    return pipelines


def _rebuild_outbox(pipeline: Pipeline):
    """The T04 outbox rebuilt from the pipeline's requests when lost."""
    from domains.construction.outreach import Outbox, OutboxEntry

    outbox = Outbox()
    for request in pipeline.requests:
        outbox.add(
            OutboxEntry(
                request=request,
                rendered_subject=request.subject or "",
                rendered_body=request.body_preview or "",
            )
        )
    return outbox


def _save_outbox(session: Session, org_id: str, pipeline: Pipeline) -> None:
    """Persist the pipeline's outbox via the shared durable envelope store."""
    if pipeline.outbox is None:
        return
    persist_outbox(session, org_id=org_id, pipeline=pipeline)


def _outbox_entries_to_views(
    rows: list[OutboxEntryRow],
) -> list[OutboxEntryView]:
    """Convert OutboxEntryRow DB rows to view models."""
    return [
        OutboxEntryView(
            id=str(row.id),
            request_id=row.request_id,
            pipeline_id=row.pipeline_id,
            status=row.status,
            email_to=row.email_to,
            email_subject=row.email_subject,
            dedup_key=row.dedup_key,
            attempts=row.attempts,
            error_text=row.error_text,
            dispatched_at=row.dispatched_at,
            created_at=row.created_at,
        )
        for row in rows
    ]


def create_outreach_router() -> APIRouter:
    """Build the outreach router over the persisted pipeline store."""
    router = APIRouter(prefix="/api/v1", tags=["outreach"])

    def _pipeline_of(session: Session, org_id: str, request_id: str) -> Pipeline | None:
        for pipeline in _pipelines(session, org_id):
            if any(r.request_id == request_id for r in pipeline.requests):
                return pipeline
        return None

    @router.get("/outreach", response_model=OutreachOverviewResponse)
    def outreach_overview(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> OutreachOverviewResponse:
        """GET /api/v1/outreach - every request across this org's pipelines,
        newest first."""
        rows = [
            _to_view(pipeline, request)
            for pipeline in _pipelines(session, org_id)
            for request in pipeline.requests
        ]
        rows.sort(key=lambda v: v.created_at, reverse=True)
        return OutreachOverviewResponse(requests=rows)

    @router.get(
        "/pipelines/{pipeline_id}/requests",
        response_model=OutreachOverviewResponse,
    )
    def pipeline_requests(
        pipeline_id: str,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> OutreachOverviewResponse:
        """GET /api/v1/pipelines/{id}/requests - one pipeline's requests."""
        pipeline = next(
            (p for p in _pipelines(session, org_id) if p.pipeline_id == pipeline_id),
            None,
        )
        if pipeline is None:
            raise HTTPException(
                status_code=404,
                detail=f"Pipeline {pipeline_id!r} nicht gefunden",
            )
        rows = [_to_view(pipeline, request) for request in pipeline.requests]
        rows.sort(key=lambda v: v.created_at, reverse=True)
        return OutreachOverviewResponse(requests=rows)

    @router.post("/requests/{request_id}/remind", response_model=ReminderResult)
    def remind(
        request_id: str,
        _user: object | None = Depends(require_role("reviewer")),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> ReminderResult:
        """POST /api/v1/requests/{id}/remind - record a follow-up via the T04 outbox.

        REVIEWER+ only (role matrix, phase B2): outreach writes are not
        ESTIMATOR work.
        """
        pipeline = _pipeline_of(session, org_id, request_id)
        if pipeline is None:
            raise HTTPException(
                status_code=404,
                detail=f"Preisanfrage {request_id!r} nicht gefunden",
            )
        try:
            _outbox_for(pipeline).record_reminder(request_id, utc_now())
        except KeyError as exc:
            raise HTTPException(
                status_code=404,
                detail=f"Preisanfrage {request_id!r} nicht gefunden",
            ) from exc
        _save_outbox(session, org_id, pipeline)

        # --- Email reminder dispatch (gated) ---
        reminders_flag = os.environ.get(_CERTUS_EMAIL_REMINDERS, "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        if reminders_flag:
            email_svc = _email_service()
            if email_svc is not None and email_svc.is_configured():
                try:
                    req = next((r for r in pipeline.requests if r.request_id == request_id), None)
                    if req is not None:
                        rendered = _try_render(pipeline, req)
                        if rendered is not None:
                            subject, body = rendered
                            supplier = next(
                                (s for s in pipeline.suppliers if s.supplier_id == req.supplier_id),
                                None,
                            )
                            if supplier and supplier.email:
                                email_svc.enqueue(
                                    session,
                                    to=supplier.email,
                                    subject=subject,
                                    body=body,
                                    pipeline_id=pipeline.pipeline_id,
                                    request_id=request_id,
                                    dedup_key=f"reminder:{request_id}",
                                    org_id=org_id,
                                )
                                email_svc.process_outbox(session)
                except Exception:
                    _logger.warning("Email reminder dispatch failed", exc_info=True)

        return ReminderResult(request_id=request_id)

    @router.post("/outbound/dispatch")
    def dispatch_outbound(
        request: Request,
        _user: object | None = Depends(require_role("reviewer")),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> dict:
        """POST /api/v1/outbound/dispatch - explicit human action to send queued emails.

        REVIEWER+ only (role matrix, phase B2).

        HARD GATE: nothing sends unless (a) a transport is explicitly
        configured (EMAIL_PROVIDER != none) AND (b) CERTUS_EMAIL_DISPATCH=1.
        Otherwise returns 409 with an honest message.
        """
        if is_demo(request):
            raise HTTPException(status_code=409, detail=DEMO_GATE_MESSAGE)
        dispatch_flag = os.environ.get(_CERTUS_EMAIL_DISPATCH, "0").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }

        email_svc = _email_service()
        if email_svc is None:
            raise HTTPException(
                status_code=409,
                detail="E-Mail-Transport nicht konfiguriert",
            )

        if not email_svc.is_configured():
            raise HTTPException(
                status_code=409,
                detail="E-Mail-Transport nicht konfiguriert",
            )

        if not dispatch_flag:
            raise HTTPException(
                status_code=409,
                detail="E-Mail-Dispatch deaktiviert (CERTUS_EMAIL_DISPATCH fehlt)",
            )

        # Process the outbox synchronously (small-batch send is fine at this scale)
        try:
            result = email_svc.process_outbox(session, org_id=org_id)
        except Exception as exc:
            raise HTTPException(
                status_code=500,
                detail=f"E-Mail-Dispatch fehlgeschlagen: {exc}",
            ) from exc

        return {
            "status": "dispatched",
            "sent": result["sent"],
            "failed": result["failed"],
            "skipped": result["skipped"],
        }

    @router.get("/email/outbox", response_model=OutboxOverviewResponse)
    def email_outbox(
        state: str | None = Query(default=None),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> OutboxOverviewResponse:
        """GET /api/v1/email/outbox - tenant-scoped outbox observability.

        Optional state filter: queued|sent|failed.
        """
        org_uuid = uuid.UUID(str(org_id))
        stmt = (
            select(OutboxEntryRow)
            .where(
                OutboxEntryRow.org_id == org_uuid,
            )
            .order_by(OutboxEntryRow.created_at.desc())
            .limit(100)
        )

        if state is not None:
            stmt = stmt.where(OutboxEntryRow.status == state)

        rows = session.scalars(stmt).all()
        return OutboxOverviewResponse(
            entries=_outbox_entries_to_views(rows),
            total=len(rows),
            dispatch_enabled=_dispatch_gate_open(),
        )

    return router
