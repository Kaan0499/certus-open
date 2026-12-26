"""Outbox store: durable T04 dispatch envelopes (org-scoped).

``snapshot_state`` deliberately excludes the transient ``Outbox`` object; its
DELIVERY STATE is durable though, so it lives in the ``outbox_entries`` table
(one row per pipeline request). The API transitions persist envelopes here and
the outreach router rehydrates them - one source of truth for T04 delivery.
"""

from __future__ import annotations

import uuid

from sqlalchemy import delete as sa_delete
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.orchestration.pipeline import Pipeline
from db.models import OutboxEntryRow
from domains.construction.outreach.dispatcher import Outbox


def persist_outbox(session: Session, *, org_id: str, pipeline: Pipeline) -> None:
    """Replace this pipeline's envelopes with the current outbox state."""
    from domains.construction.outreach.dispatcher import OutboxEntry

    org_uuid = _uuid(str(org_id))
    session.execute(
        sa_delete(OutboxEntryRow).where(
            OutboxEntryRow.org_id == org_uuid,
            OutboxEntryRow.pipeline_id == pipeline.pipeline_id,
        )
    )
    outbox = getattr(pipeline, "outbox", None)
    if outbox is None:
        return
    for entry in outbox.entries:  # type: ignore[union-attr]
        assert isinstance(entry, OutboxEntry)
        session.add(
            OutboxEntryRow(
                org_id=org_uuid,
                pipeline_id=pipeline.pipeline_id,
                request_id=entry.request.request_id,
                status=entry.status.value,
                dispatched_at=entry.dispatched_at,
                data={
                    "request": entry.request.model_dump(mode="json"),
                    "rendered_subject": entry.rendered_subject or "",
                    "rendered_body": entry.rendered_body or "",
                    "reminder_count": int(entry.reminder_count),
                    "next_reminder_at": (
                        entry.next_reminder_at.isoformat() if entry.next_reminder_at else None
                    ),
                },
            )
        )
    session.flush()


def load_outbox(session: Session, *, org_id: str, pipeline_id: str) -> Outbox | None:
    """Rehydrate the persisted Outbox, or None when nothing was ever sent."""
    from datetime import datetime as _dt

    from domains.construction.outreach.dispatcher import Outbox, OutboxEntry
    from spec.contracts.supplier import PriceRequest, RequestStatus

    rows = (
        session.scalars(
            select(OutboxEntryRow).where(
                OutboxEntryRow.org_id == _uuid(org_id),
                OutboxEntryRow.pipeline_id == pipeline_id,
            )
        )
        .unique()
        .all()
    )
    if not rows:
        return None
    outbox = Outbox()
    for row in rows:
        payload = row.data or {}
        next_reminder = payload.get("next_reminder_at")
        outbox.add(
            OutboxEntry(
                request=PriceRequest.model_validate(payload["request"]),
                rendered_subject=payload.get("rendered_subject", ""),
                rendered_body=payload.get("rendered_body", ""),
                dispatched_at=row.dispatched_at,
                status=RequestStatus(row.status),
                reminder_count=int(payload.get("reminder_count", 0)),
                next_reminder_at=(_dt.fromisoformat(next_reminder) if next_reminder else None),
            )
        )
    return outbox


def _uuid(value: str) -> uuid.UUID:
    return uuid.UUID(str(value))


__all__ = ["load_outbox", "persist_outbox"]
