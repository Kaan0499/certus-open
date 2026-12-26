"""AwardRecord - "who won what, at what price".

The core OSINT datum: a contract awarded to a resolved winner by a contracting
authority. Populated from public award notices (TED contract-award notices,
USP.gv.at, eForms XML, public news). ``notice_id`` links back to the tender
notice when the same tender produced both (nullable: some sources only carry
the award).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, ForeignKey, Index, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, StringArrayType, TimestampMixin
from db.models.enums import AwardSource, enum_column


class AwardRecord(Base, TimestampMixin):
    """One contract award (winner + value + date) from a public source."""

    __tablename__ = "award_records"
    __table_args__ = (
        # Idempotency: the same notice cannot award the same winner twice on
        # the same date. Dedupe key required by the ingestion contract.
        UniqueConstraint(
            "notice_id",
            "winner_entity_id",
            "award_date",
            name="uq_award_records_dedup",
        ),
        # cpv_codes containment lookups: GIN on Postgres, btree elsewhere.
        Index(
            "ix_award_records_cpv_codes",
            "cpv_codes",
            postgresql_using="gin",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    # Links to the tender notice when the source carries both. NULL when the
    # award exists without a matching notice record (e.g. older award notices).
    notice_id: Mapped[str | None] = mapped_column(
        String(200),
        ForeignKey("tender_notices.notice_id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tender_title: Mapped[str] = mapped_column(String(500), nullable=False)
    cpv_codes: Mapped[list] = mapped_column(StringArrayType, default=list, nullable=False)
    contracting_authority_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    winner_entity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("entities.id", ondelete="SET NULL"), nullable=True, index=True
    )
    award_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), default="EUR", nullable=False)
    award_date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    # NUTS code or Austrian state where the work is performed.
    region: Mapped[str | None] = mapped_column(String(16), nullable=True, index=True)
    procedure_type: Mapped[str | None] = mapped_column(String(64), nullable=True)
    source: Mapped[AwardSource] = mapped_column(enum_column(AwardSource), nullable=False)
    source_url: Mapped[str] = mapped_column(String(2000), nullable=False)
    raw_data: Mapped[dict | None] = mapped_column(JsonType, nullable=True)

    # NULL = public/global; set when an org claims or saves the record.
    org_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    def __repr__(self) -> str:
        return (
            f"<AwardRecord {self.tender_title[:40]!r} "
            f"value={self.award_value} date={self.award_date}>"
        )
