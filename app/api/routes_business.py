"""Business-enabling endpoints: full audit-trail export + usage metering.

- ``GET /api/v1/audit/export?format=csv|json`` — the complete org-scoped audit
  trail in one response (compliance-grade: every recorded event, ordered).
- ``GET /api/v1/usage`` — per-org metering (uploads, quotes, exports, audit
  volume) that usage-based pricing can bill against.
"""

from __future__ import annotations

import csv
import io
from typing import Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from db.models import AuditLog, PipelineRun, SupplierQuote, Tender

from .deps import get_session, get_tenant_id
from .security import require_role

router = APIRouter(tags=["business"])


def _uuid(value: str):
    import uuid as _uuid_mod

    return _uuid_mod.UUID(str(value))


@router.get("/api/v1/audit/export")
def export_audit_trail(
    format: str | None = Query(None, pattern="^(csv|json)$"),
    limit: int = Query(5000, ge=1, le=50000),
    session=Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user: Any | None = Depends(require_role("reviewer")),
):
    """The org's full audit trail, oldest first — nothing summarized away.

    REVIEWER+ only (F21, security-testing 2026-09-20): the trail exposes
    every member's activity, so estimators and read-scoped API keys are 403
    under JWT auth; dev mode (no JWT) stays anonymous as before.
    """
    rows = session.scalars(
        select(AuditLog)
        .where(AuditLog.org_id == _uuid(org_id))
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
        .limit(limit)
    ).all()
    records = [
        {
            "id": str(r.id),
            "created_at": r.created_at.isoformat(),
            "task_id": r.task_id,
            "agent_id": r.agent_id,
            "model": r.model,
            "role": r.role.value,
            "event": r.event.value,
            "summary": r.summary,
            "decisions": r.decisions or [],
            "artifacts": r.artifacts or [],
            "errors": r.errors or [],
        }
        for r in rows
    ]
    if format == "csv":
        buf = io.StringIO()
        writer = csv.DictWriter(
            buf,
            fieldnames=[
                "id",
                "created_at",
                "task_id",
                "agent_id",
                "model",
                "role",
                "event",
                "summary",
            ],
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(records)
        return PlainTextResponse(
            buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=audit-{org_id[:8]}.csv"},
        )
    return {"org_id": org_id, "count": len(records), "entries": records}


@router.get("/api/v1/usage")
def usage(
    session=Depends(get_session),
    org_id: str = Depends(get_tenant_id),
    _user: Any | None = Depends(require_role("reviewer")),
):
    """Metering counters for this org (usage-based pricing groundwork).

    REVIEWER+ only (F21, security-testing 2026-09-20) - same rationale as
    the audit export: billing-relevant volume is operational data.
    """
    ouid = _uuid(org_id)
    tenders = session.scalar(select(func.count()).select_from(Tender).where(Tender.org_id == ouid))
    pipelines = session.scalar(
        select(func.count()).select_from(PipelineRun).where(PipelineRun.org_id == ouid)
    )
    quotes = session.scalar(
        select(func.count()).select_from(SupplierQuote).where(SupplierQuote.org_id == ouid)
    )
    priced_lines = 0
    for (items,) in session.execute(
        select(SupplierQuote.items).where(SupplierQuote.org_id == ouid)
    ):
        priced_lines += len(items or [])
    audit_events = session.scalar(
        select(func.count()).select_from(AuditLog).where(AuditLog.org_id == ouid)
    )

    return {
        "org_id": org_id,
        "tenders": tenders,
        "pipeline_runs": pipelines,
        "quotes_received": quotes,
        "priced_lines": priced_lines,
        "audit_events": audit_events,
    }
