"""Outreach request/response models.

The view mirrors the frontend ``PriceRequestView`` (app/web/src/api/types.ts):
``status`` and ``channel`` serialize to the contract enum's value strings.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class PriceRequestView(BaseModel):
    """One PriceRequest as the UI renders it."""

    request_id: str
    tender_id: str
    package_id: str
    supplier_id: str
    channel: str
    status: str
    created_at: str
    sent_at: str | None = None
    due_at: str | None = None
    subject: str | None = None
    body_preview: str | None = None
    disclosed_positions: list[str] = Field(default_factory=list)


class OutreachOverviewResponse(BaseModel):
    """Response of GET /api/v1/outreach and GET /api/v1/pipelines/{id}/requests."""

    requests: list[PriceRequestView] = Field(default_factory=list)


class ReminderResult(BaseModel):
    """Response of POST /api/v1/requests/{request_id}/remind."""

    request_id: str


# ---------------------------------------------------------------------------
# Email outbox observability
# ---------------------------------------------------------------------------


class OutboxEntryView(BaseModel):
    """One email outbox entry for observability."""

    id: str
    request_id: str
    pipeline_id: str
    status: str
    email_to: str | None = None
    email_subject: str | None = None
    dedup_key: str | None = None
    attempts: int = 0
    error_text: str | None = None
    dispatched_at: datetime | None = None
    created_at: datetime


class OutboxOverviewResponse(BaseModel):
    """Response of GET /api/v1/email/outbox."""

    entries: list[OutboxEntryView] = Field(default_factory=list)
    total: int = 0
    #: Read-only gate observability: would POST /outbound/dispatch send right
    #: now (CERTUS_EMAIL_DISPATCH set AND a non-DryRun transport configured)?
    #: Purely informational - the dispatch endpoint keeps its own hard gate.
    dispatch_enabled: bool = False
