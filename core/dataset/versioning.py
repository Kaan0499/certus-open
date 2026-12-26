"""Versioning: append-only version history for dataset artifacts.

Old versions are never deleted (like the ledger). The version history of an
artifact is the set of append-only ``audit_log`` rows tagged with
``task_id="dataset:{artifact_id}"`` - written by ``ingestion`` on every
upload. No dedicated history table is needed; the audit log is the ledger.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.dataset.ingestion import DATASET_TASK_PREFIX
from db.models import AuditLog


async def list_versions(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    artifact_id: uuid.UUID,
) -> list[AuditLog]:
    """Queryable, append-only version history for one artifact."""
    stmt = (
        select(AuditLog)
        .where(
            AuditLog.org_id == org_id,
            AuditLog.task_id == f"{DATASET_TASK_PREFIX}{artifact_id}",
        )
        .order_by(AuditLog.created_at.asc())
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


__all__ = ["list_versions"]
