"""Pricing-Reference global tables (Wave 1).

``pricing_atlas`` / ``stlb_texts`` / ``kalkulation_rules`` are GLOBAL
reference data — market-wide reference knowledge, curated
centrally, not per tenant. Like ``regulations`` / ``regulation_classes``
(0009) they deliberately do NOT carry ``OrgScopedMixin``: there is no
``org_id``, the repository layer never filters these tables by tenant.

Supabase note: RLS must allow authenticated READS for these tables (no
org_id filter) — a SELECT policy for ``authenticated`` per table, while
writes stay on the curation path (service role). Tenant linkage lives on the
tenant side: ``vault_records.atlas_id`` references ``pricing_atlas.id``.
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import Date, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, JsonType, TimestampMixin, UpdatedAtMixin


class PricingAtlas(Base, TimestampMixin, UpdatedAtMixin):
    """One market price range for a position."""

    __tablename__ = "pricing_atlas"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=sa.text("gen_random_uuid()")
    )
    atlas_code: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    position_text: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    trade: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    region: Mapped[str] = mapped_column(
        String(10), nullable=False, default="DE", server_default="DE", index=True
    )
    time_h: Mapped[Decimal | None] = mapped_column(Numeric(8, 3), nullable=True)
    price_low: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_mid: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    price_high: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    labor_component: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    material_component: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    equipment_component: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    source: Mapped[str] = mapped_column(String(50), nullable=False)
    price_date: Mapped[date] = mapped_column(Date, nullable=False)
    valid_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    valid_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    confidence: Mapped[str] = mapped_column(
        String(10), nullable=False, default="MEDIUM", server_default="MEDIUM"
    )

    def __repr__(self) -> str:
        return f"<PricingAtlas {self.atlas_code} {self.unit} {self.price_low}-{self.price_high}>"


class StlbText(Base, TimestampMixin, UpdatedAtMixin):
    """One canonical position text with match keywords."""

    __tablename__ = "stlb_texts"
    __table_args__ = (
        UniqueConstraint(
            "stlb_code",
            "source",
            name="uq_stlb_texts_code_source",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=sa.text("gen_random_uuid()")
    )
    stlb_code: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    trade_area: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    unit: Mapped[str | None] = mapped_column(String(10), nullable=True)
    keywords: Mapped[list | None] = mapped_column(JsonType, nullable=True)
    attributes: Mapped[dict | None] = mapped_column(JsonType, nullable=True)
    source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="EXAMPLE", server_default="EXAMPLE"
    )

    def __repr__(self) -> str:
        return f"<StlbText {self.stlb_code} {self.unit}>"


class KalkulationRule(Base, TimestampMixin, UpdatedAtMixin):
    """One bottom-up cost build rule / surcharge."""

    __tablename__ = "kalkulation_rules"

    id: Mapped[uuid.UUID] = mapped_column(
        primary_key=True, default=uuid.uuid4, server_default=sa.text("gen_random_uuid()")
    )
    rule_type: Mapped[str] = mapped_column(String(30), nullable=False)
    component: Mapped[str] = mapped_column(String(60), nullable=False)
    base: Mapped[str | None] = mapped_column(String(30), nullable=True)
    rate: Mapped[Decimal | None] = mapped_column(Numeric(12, 4), nullable=True)
    percentage: Mapped[Decimal | None] = mapped_column(Numeric(6, 3), nullable=True)
    unit: Mapped[str | None] = mapped_column(String(10), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    trade: Mapped[str | None] = mapped_column(String(30), nullable=True)
    source: Mapped[str | None] = mapped_column(
        String(50), nullable=True, default="EXAMPLE", server_default="EXAMPLE"
    )

    def __repr__(self) -> str:
        return f"<KalkulationRule {self.rule_type} {self.component}>"


__all__ = ["KalkulationRule", "PricingAtlas", "StlbText"]
