"""AuditLog - the persisted, queryable version of tasks/ledger.jsonl.

Mirrors spec/contracts/ledger.py LedgerEntry field-for-field (minus the JSONL
serialization helpers). Append-only by contract: the store never deletes or
rewrites a row (see core/persistence/audit_store.py).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa
from sqlalchemy import Float, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin
from db.models.enums import AuditEvent, AuditRole, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.organization import Organization


class AuditLog(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "audit_log"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    task_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    agent_id: Mapped[str] = mapped_column(String(200), nullable=False)
    model: Mapped[str] = mapped_column(String(200), nullable=False)
    role: Mapped[AuditRole] = mapped_column(enum_column(AuditRole), nullable=False)
    event: Mapped[AuditEvent] = mapped_column(enum_column(AuditEvent), nullable=False, index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    decisions: Mapped[list[dict] | None] = mapped_column(JsonType, nullable=True)
    artifacts: Mapped[list[dict] | None] = mapped_column(JsonType, nullable=True)
    errors: Mapped[list[dict] | None] = mapped_column(JsonType, nullable=True)
    next_actions: Mapped[list[dict] | None] = mapped_column(JsonType, nullable=True)
    confidence: Mapped[float | None] = mapped_column(Float, nullable=True)
    citations: Mapped[list[dict] | None] = mapped_column(JsonType, nullable=True)
    # DB-clock primary, app clock fallback: audit timestamps must survive
    # app-server clock skew (NTP drift) - now() is authoritative. func.now()
    # renders CURRENT_TIMESTAMP (SQLite) / now() (Postgres) portably.
    created_at: Mapped[datetime] = mapped_column(
        default=utc_now, server_default=sa.func.now(), nullable=False
    )

    organization: Mapped[Organization] = relationship(back_populates="audit_logs")

    def __repr__(self) -> str:
        return f"<AuditLog {self.event.value} task={self.task_id}>"
