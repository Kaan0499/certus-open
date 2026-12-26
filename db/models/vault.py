"""Vault tables (ARCHITECTURE_v3.1 D3/D4, WS-2) — the priced-position memory.

``vault_records`` is the tenant-scoped pgvector table of valorized past
positions; every record carries full provenance (P2 — every price has
provenance) and quality flags. ``vault_feedback`` is the D4 feedback
write-back: accepted/corrected prices, always provenance=user-confirmed.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import Date, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from db.base import (
    Base,
    EmbeddingType,
    JsonType,
    OrgScopedMixin,
    StringArrayType,
    TimestampMixin,
    UpdatedAtMixin,
)

if TYPE_CHECKING:
    pass


class VaultRecord(Base, OrgScopedMixin, TimestampMixin, UpdatedAtMixin):
    """One past priced position with provenance + embedding (D4)."""

    __tablename__ = "vault_records"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    position_text: Mapped[str] = mapped_column(Text, nullable=False)
    gaeb_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    price_raw: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    price_valorized: Mapped[Decimal | None] = mapped_column(Numeric(14, 4), nullable=True)
    date: Mapped[date] = mapped_column(Date, nullable=False, index=True)
    supplier: Mapped[str | None] = mapped_column(String(255), nullable=True)
    project: Mapped[str | None] = mapped_column(String(255), nullable=True)
    provenance: Mapped[dict] = mapped_column(JsonType, nullable=False)
    quality: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(EmbeddingType, nullable=True)
    # Pricing-reference links (Wave 1).
    atlas_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pricing_atlas.id"), nullable=True
    )
    stlb_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    price_range_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_range_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    component_breakdown: Mapped[dict | None] = mapped_column(JsonType, nullable=True)

    feedback: Mapped[list[VaultFeedback]] = relationship(back_populates="record")

    def __repr__(self) -> str:
        return f"<VaultRecord {self.gaeb_code} {self.unit} raw={self.price_raw}>"


class VaultFeedback(Base, OrgScopedMixin, TimestampMixin):
    """D4 feedback write-back: accepted/corrected prices with provenance.

    ``provenance`` defaults to ``user-confirmed`` — a feedback row IS the
    human confirmation trail (P2). ``price_before``/``price_after`` capture
    the correction delta; for an acceptance both equal the raw price.

    One row per (record, action): a double-confirm must never inflate the
    D8 accepted_feedback_count (repository.write_back returns the existing
    row idempotently; the unique constraint is the DB-level backstop).
    """

    __tablename__ = "vault_feedback"
    __table_args__ = (
        UniqueConstraint(
            "vault_record_id",
            "action",
            name="uq_vault_feedback_record_action",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    vault_record_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("vault_records.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(String(16), nullable=False)
    price_before: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    price_after: Mapped[Decimal] = mapped_column(Numeric(14, 4), nullable=False)
    provenance: Mapped[str] = mapped_column(
        String(64), nullable=False, default="user-confirmed", server_default="user-confirmed"
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    record: Mapped[VaultRecord] = relationship(back_populates="feedback")

    def __repr__(self) -> str:
        return f"<VaultFeedback {self.action} {self.price_before}->{self.price_after}>"


__all__ = ["VaultFeedback", "VaultRecord"]
