"""TenderNotice - metadata about a public tender notice (TED/USP/eForms).

Unlike tenant tables, ``tender_notices`` is GLOBAL: public notices are not
owned by an org. ``org_id`` is NULLABLE and only set when a user "claims" or
"saves" a notice into their org. RLS therefore treats NULL-org rows as
public and org-scoped rows as tenant data (see migration 0002).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import Base, JsonType, StringArrayType, TimestampMixin
from db.models.enums import NoticeSource, ProcedureType, ThresholdType, enum_column
from spec.contracts.base import utc_now

if TYPE_CHECKING:
    from db.models.organization import Organization


class TenderNotice(Base, TimestampMixin):
    """One public tender notice (metadata, not the LV itself)."""

    __tablename__ = "tender_notices"
    __table_args__ = (
        # notice_id is unique across sources (TED/USP/eForms use distinct
        # id spaces; dedup keeps a single canonical record per tender).
        UniqueConstraint("notice_id", name="uq_tender_notices_notice_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    notice_id: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    source: Mapped[NoticeSource] = mapped_column(enum_column(NoticeSource), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cpv_codes: Mapped[list | None] = mapped_column(StringArrayType, nullable=True)
    country: Mapped[str] = mapped_column(String(2), default="AT", nullable=False)
    contracting_authority: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    estimated_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str | None] = mapped_column(String(3), nullable=True)
    deadline: Mapped[datetime | None] = mapped_column(nullable=True)
    publication_date: Mapped[datetime | None] = mapped_column(nullable=True)
    threshold_type: Mapped[ThresholdType | None] = mapped_column(
        enum_column(ThresholdType), nullable=True
    )
    procedure_type: Mapped[ProcedureType | None] = mapped_column(
        enum_column(ProcedureType), nullable=True
    )
    award_result: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    raw_xml: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    ingested_at: Mapped[datetime] = mapped_column(default=utc_now, nullable=False)

    # NULL = public/global; set when an org claims or saves the notice.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    organization: Mapped[Organization | None] = relationship(back_populates="tender_notices")

    def __repr__(self) -> str:
        return f"<TenderNotice {self.notice_id!r} source={self.source.value}>"
