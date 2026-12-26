"""SkillsCard - one anonymized per-trade price-knowledge card (Skills-Karte).

A card is the aggregate the consent template describes: "Zusammenfassungen
von Preiswissen je Gewerk" - robust per-trade price statistics built ONLY
from consented client price data (see ``org_consents``), stripped of every
identifying detail before aggregation. The table is GLOBAL reference data
(like ``pricing_atlas`` / ``stlb_texts`` rows - no org_id): one client's individual
prices are never recoverable from a card, by construction:

- no position text, no GAEB code, no supplier, no project, no provenance,
  no org references ever reach this table - only the Trade label, the
  canonical unit, robust price statistics and the counts;
- a card only exists when at least ``MIN_CARD_ORGS`` organisations and
  ``MIN_CARD_SAMPLES`` records contributed (k-anonymity across clients -
  a single-client "card" would just be that client's price list).

Written exclusively by the operator rebuild job
(``domains/construction/skills_cards/service.rebuild_skills_cards``) on a
privileged session; every authenticated org may read (the cards improve
everyone's suggestions - that is the deal the consent describes).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import Date, Integer, Numeric, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from db.base import Base, TimestampMixin

#: k-anonymity guard: minimum contributing organisations per card.
MIN_CARD_ORGS = 2

#: Robustness guard: minimum contributing records per card.
MIN_CARD_SAMPLES = 8


class SkillsCard(Base, TimestampMixin):
    """One (trade, unit) aggregate card - anonymized cross-client price knowledge."""

    __tablename__ = "skills_cards"
    __table_args__ = (UniqueConstraint("trade", "unit", name="uq_skills_cards_trade_unit"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    #: Canonical Trade enum value (spec.contracts.packaging.Trade), e.g. "Erdarbeiten".
    trade: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    #: Canonical unit (parser_onlv.units.normalize_unit), e.g. "m3".
    unit: Mapped[str] = mapped_column(String(16), nullable=False)
    #: How many records and how many distinct organisations contributed.
    sample_size: Mapped[int] = mapped_column(Integer, nullable=False)
    org_count: Mapped[int] = mapped_column(Integer, nullable=False)
    #: Robust price statistics (EUR/unit): interquartile low / median / high.
    price_low: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    price_mid: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    price_high: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    #: Underlying data window (day precision of the aggregate, never of a
    #: single record - the min/max over ALL contributing records).
    date_from: Mapped[date] = mapped_column(Date, nullable=False)
    date_to: Mapped[date] = mapped_column(Date, nullable=False)

    def __repr__(self) -> str:
        return (
            f"<SkillsCard {self.trade} {self.unit} n={self.sample_size} "
            f"orgs={self.org_count} mid={self.price_mid}>"
        )


__all__ = ["MIN_CARD_ORGS", "MIN_CARD_SAMPLES", "SkillsCard"]
