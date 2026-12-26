"""Skills-Karten service — the privileged rebuild job + lookups.

``rebuild_skills_cards`` is the operator job that turns consented vault
data into the anonymized ``skills_cards`` table. It MUST run on a
privileged (owner) session: it reads ``vault_records`` ACROSS tenants,
which the RLS-enforced app sessions deliberately cannot do. The blast
radius is bounded by construction — the only cross-tenant data that ever
leaves this function is the anonymized aggregate (see the builder), and a
revoked org drops out of the NEXT rebuild automatically (the consent §6
"keine weitere Verarbeitung": the builder only reads granted consents).

``lookup_card`` is the runtime read for the pricing agent and the pricing
API: a plain per-(trade, unit) SELECT, safe on any session (the table is
global reference data, no org scoping).

Transaction policy: both functions only ``flush`` — the CALLER commits
(the pipeline keeps its no-commit-inside-domain-methods discipline).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from db.models.enums import ConsentStatus
from db.models.org_consent import CONSENT_KIND_SKILLS_CARDS, OrgConsent
from db.models.skills_card import SkillsCard
from db.models.vault import VaultRecord
from domains.construction.skills_cards.builder import (
    BuildCounts,
    ConsentRow,
    build_cards,
)
from spec.contracts.packaging import Trade

#: Confidence a cold-start skills-card suggestion carries (documented
#: constant, deliberately low: an anonymized cross-client median is weaker
#: evidence than a vault match or an atlas reference).
SKILLS_CARD_CONFIDENCE = 0.30


@dataclass(frozen=True)
class SkillsCardRef:
    """The additive reference overlay the pricing agent attaches to a
    suggestion — the same shape the API returns for one card."""

    trade: str
    unit: str
    price_low: Decimal
    price_mid: Decimal
    price_high: Decimal
    sample_size: int
    org_count: int
    date_from: date
    date_to: date

    def as_citation(self) -> dict:
        """The P2 citation payload (belegt und prüfbar) for a suggestion."""
        return {
            "skills_card": {
                "trade": self.trade,
                "unit": self.unit,
                "price_low": str(self.price_low),
                "price_mid": str(self.price_mid),
                "price_high": str(self.price_high),
                "sample_size": self.sample_size,
                "org_count": self.org_count,
                "date_from": self.date_from.isoformat(),
                "date_to": self.date_to.isoformat(),
            }
        }


@dataclass(frozen=True)
class RebuildReport:
    """What one rebuild did — every record accounted for (BuildCounts)."""

    orgs_active: int
    cards_built: int
    counts: BuildCounts

    def summary(self) -> str:
        return (
            f"orgs_active={self.orgs_active} cards_built={self.cards_built} "
            f"[{self.counts.summary()}]"
        )


def active_scopes(session: Session) -> dict[str, set[Trade]]:
    """The orgs with a GRANTED skills-cards consent and their trade scope."""
    consents = session.scalars(
        select(OrgConsent).where(
            OrgConsent.kind == CONSENT_KIND_SKILLS_CARDS,
            OrgConsent.status == ConsentStatus.GRANTED,
        )
    ).all()
    return {
        str(consent.org_id): {Trade(value) for value in consent.scope_trades if _valid_trade(value)}
        for consent in consents
    }


def _valid_trade(value: str) -> bool:
    """True when ``value`` is a canonical Trade enum value."""
    try:
        Trade(value)
    except ValueError:
        return False
    return True


def rebuild_skills_cards(session: Session) -> RebuildReport:
    """Rebuild the whole ``skills_cards`` table from consented data.

    Rebuild semantics are EXACT: the table is replaced (delete + insert in
    one transaction), so a card always reflects exactly the currently
    granted consents — a revoked org disappears on the next run, and an
    empty consent world yields an empty card table, never stale cards.
    """
    scopes = active_scopes(session)
    rows: list[ConsentRow] = []
    if scopes:
        records = session.execute(
            select(
                VaultRecord.org_id,
                VaultRecord.gaeb_code,
                VaultRecord.position_text,
                VaultRecord.unit,
                VaultRecord.price_raw,
                VaultRecord.price_valorized,
                VaultRecord.date,
            ).where(VaultRecord.org_id.in_(list(scopes.keys())))
        ).all()
        for org_id, gaeb_code, position_text, unit, price_raw, price_valorized, when in records:
            price = price_valorized if price_valorized is not None else price_raw
            if price is None:
                continue  # counted as dropped_price by the builder contract
            rows.append(
                ConsentRow(
                    org_id=str(org_id),
                    gaeb_code=gaeb_code,
                    position_text=position_text or "",
                    unit=unit,
                    price=price,
                    date=when,
                )
            )
    cards, counts = build_cards(rows, scopes)
    session.execute(delete(SkillsCard))
    for card in cards:
        session.add(
            SkillsCard(
                trade=card.trade,
                unit=card.unit,
                sample_size=card.sample_size,
                org_count=card.org_count,
                price_low=card.price_low,
                price_mid=card.price_mid,
                price_high=card.price_high,
                date_from=card.date_from,
                date_to=card.date_to,
            )
        )
    session.flush()
    return RebuildReport(orgs_active=len(scopes), cards_built=len(cards), counts=counts)


def lookup_card(session: Session, trade: Trade, unit: str) -> SkillsCardRef | None:
    """The card for one (trade, canonical unit), or None when none exists."""
    card = session.scalar(
        select(SkillsCard).where(SkillsCard.trade == trade.value, SkillsCard.unit == unit)
    )
    if card is None:
        return None
    return SkillsCardRef(
        trade=card.trade,
        unit=card.unit,
        price_low=card.price_low,
        price_mid=card.price_mid,
        price_high=card.price_high,
        sample_size=card.sample_size,
        org_count=card.org_count,
        date_from=card.date_from,
        date_to=card.date_to,
    )


__all__ = [
    "SKILLS_CARD_CONFIDENCE",
    "RebuildReport",
    "SkillsCardRef",
    "active_scopes",
    "lookup_card",
    "rebuild_skills_cards",
]
