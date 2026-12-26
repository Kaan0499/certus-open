"""Export store: persist export records WITH the human-approval gate.

THE GATE IS ENFORCED HERE: an ExportRecord can only be created when
``approved_by`` is set. ``approved_by is NULL`` means NOT approved - the
export never happened. The orchestrator's own
``HumanConfirmationRequiredError`` (T10) still fires at the pipeline level;
this store refuses to persist a record that would claim an unapproved export.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from core.orchestration.errors import HumanConfirmationRequiredError
from db.models import ExportRecord


async def create_export_record(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    priced_lv_id: uuid.UUID,
    compliance_report_id: uuid.UUID,
    approved_by: uuid.UUID | None,
    approved_at: datetime | None = None,
    file_sha: str | None = None,
    round_trip_verified: bool = False,
    exported_at: datetime | None = None,
) -> ExportRecord:
    """Create an export audit record; raises unless a human approved."""
    if approved_by is None:
        raise HumanConfirmationRequiredError(
            "export record refused: explicit human approval (approved_by) "
            "is required before an export may be persisted"
        )
    if approved_at is None:
        from spec.contracts.base import utc_now

        approved_at = utc_now()
    row = ExportRecord(
        org_id=org_id,
        priced_lv_id=priced_lv_id,
        compliance_report_id=compliance_report_id,
        approved_by=approved_by,
        approved_at=approved_at,
        file_sha=file_sha,
        round_trip_verified=round_trip_verified,
        exported_at=exported_at,
    )
    session.add(row)
    await session.flush()
    return row


__all__ = ["create_export_record"]
