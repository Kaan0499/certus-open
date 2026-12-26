"""OutboxEntry - persisted T04 dispatch envelope per pipeline request.

Replaces the retired WS-1 ``outbox_entries`` table with an org-scoped row on
the surviving registry: one row per (pipeline, request) carrying the entry's
delivery status and serialized payload, so reminders survive a restart.

Extended (0012_email_outbox): email transport columns are nullable and
populated when the row is enqueued via :class:`core.email.service.EmailService`.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, OrgScopedMixin, TimestampMixin
from spec.contracts.base import utc_now

if TYPE_CHECKING:  # pragma: no cover - typing only
    from db.models.organization import Organization


class OutboxEntryRow(Base, OrgScopedMixin, TimestampMixin):
    __tablename__ = "outbox_entries"
    __table_args__ = (Index("ix_outbox_pipeline_request", "pipeline_id", "request_id"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    pipeline_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    request_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    #: Serialized OutboxEntry payload (rendered subject/body, dispatch state).
    data: Mapped[dict] = mapped_column(JsonType, nullable=False)
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    # --- Email transport columns (nullable, populated by core.email) ---
    email_to: Mapped[str | None] = mapped_column(String(254), nullable=True, index=True)
    email_subject: Mapped[str | None] = mapped_column(String(512), nullable=True)
    email_body_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_body_html: Mapped[str | None] = mapped_column(Text, nullable=True)
    email_headers: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    dedup_key: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    error_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    attempts: Mapped[int] = mapped_column(default=0, nullable=False)

    organization: Mapped[Organization] = relationship(back_populates="outbox_entries")

    def __repr__(self) -> str:  # pragma: no cover - debug only
        return f"<OutboxEntry {self.request_id} status={self.status}>"
