"""Audit store: append a LedgerEntry to the audit_log table.

Mirrors ``spec.contracts.ledger.append_entry`` semantics: append-only, never
delete, never rewrite. Rows are only ever INSERTed; there is deliberately no
update/delete path in this store.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import AuditLog
from db.models.enums import AuditEvent, AuditRole
from spec.contracts.ledger import Event, LedgerEntry, Role


def _role(value: Role) -> AuditRole:
    return AuditRole(value.value)


def _event(value: Event) -> AuditEvent:
    return AuditEvent(value.value)


async def append_audit_entry(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    entry: LedgerEntry,
) -> AuditLog:
    """Append one LedgerEntry as an audit_log row (append-only)."""
    row = AuditLog(
        org_id=org_id,
        task_id=entry.task_id,
        agent_id=entry.agent_id,
        model=entry.model,
        role=_role(entry.role),
        event=_event(entry.event),
        summary=entry.summary,
        decisions=[str(d) for d in entry.decisions],
        artifacts=[str(a) for a in entry.artifacts],
        errors=[str(e) for e in entry.errors],
        next_actions=[str(a) for a in entry.next_actions],
        confidence=entry.confidence,
        citations=[str(c) for c in entry.citations],
    )
    session.add(row)
    await session.flush()
    return row


async def list_audit_entries(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    limit: int = 200,
    offset: int = 0,
    event: str | None = None,
    task_id: str | None = None,
) -> list[AuditLog]:
    stmt = select(AuditLog).where(AuditLog.org_id == org_id)
    if event is not None:
        stmt = stmt.where(AuditLog.event == AuditEvent(event))
    if task_id is not None:
        stmt = stmt.where(AuditLog.task_id == task_id)
    stmt = stmt.order_by(AuditLog.created_at.desc()).limit(limit).offset(offset)
    result = await session.execute(stmt)
    return list(result.scalars().all())


__all__ = ["append_audit_entry", "list_audit_entries"]
