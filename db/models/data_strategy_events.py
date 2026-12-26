"""Data-strategy events (ARCHITECTURE_v3.1 D11, WS-4).

Every pricing suggestion leaves a trail: suggestion → confidence →
accept/edit/flag. An EDIT event pairs with the ORIGINAL suggestion event via
``original_event_id`` (the edit+original-confidence pairing D11 mandates) so
calibration can compare human-corrected prices against the model's
confidence at suggestion time.
"""

from __future__ import annotations

import uuid

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, OrgScopedMixin, StringArrayType, TimestampMixin


class PricingEvent(Base, OrgScopedMixin, TimestampMixin):
    """One pricing-pipeline event feeding calibration (D11)."""

    __tablename__ = "pricing_events"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    position_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    gaeb_code: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    confidence: Mapped[float | None] = mapped_column(nullable=True)
    original_confidence: Mapped[float | None] = mapped_column(nullable=True)
    original_event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("pricing_events.id", ondelete="SET NULL"), nullable=True, index=True
    )
    suggestion: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    vetoes: Mapped[list[str]] = mapped_column(StringArrayType, default=list, nullable=False)
    payload: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)

    def __repr__(self) -> str:
        return f"<PricingEvent {self.event_type} conf={self.confidence}>"


__all__ = ["PricingEvent"]
