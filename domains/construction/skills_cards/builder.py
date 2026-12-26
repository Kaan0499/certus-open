"""Skills-Karten builder — the pure aggregation core (anonymizing by construction).

Input: vault rows the CONSENTED organisations contributed, plus each org's
consented trade scope (``{org_id: {Trade, ...}}`` — from ``org_consents``).

Output: one ``CardAggregate`` per (trade, canonical unit) — the anonymized
per-trade price knowledge the consent template describes ("Zusammenfassungen
von Preiswissen je Gewerk").

Anonymization is structural, not a scrub step: a card carries ONLY the
trade label, the canonical unit, robust price statistics (P25 / median /
P75), the counts and the aggregate date window. Position text, GAEB codes,
supplier, project, provenance and every org reference stay behind in the
builder and can never reach a card row.

Honesty guards (fail closed — never a card that leaks one client):

- only records whose org has an ACTIVE consent listing the resolved trade;
- only records with a canonical unit (unknown spellings are skipped, never
  coerced — same rule as the vault bridge);
- a card exists only above ``MIN_CARD_ORGS`` organisations AND
  ``MIN_CARD_SAMPLES`` records (k-anonymity across clients: a single-client
  "card" would just be that client's price list).

Pure stdlib statistics (``statistics.quantiles`` inclusive) over ``Decimal``
values — no float rounding anywhere near a price.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from db.models.skills_card import MIN_CARD_ORGS, MIN_CARD_SAMPLES
from domains.construction.parser_onlv.units import normalize_unit
from domains.construction.skills_cards.resolver import resolve_trade
from spec.contracts.packaging import Trade

_CENT = Decimal("0.01")


@dataclass(frozen=True)
class ConsentRow:
    """One vault record, already stripped to what the builder may see.

    ``price`` is the effective price (valorized when present, else raw) —
    the caller resolves that policy once, mirroring the vault bridge.
    """

    org_id: str
    gaeb_code: str | None
    position_text: str
    unit: str | None
    price: Decimal
    date: date


@dataclass(frozen=True)
class CardAggregate:
    """One anonymized (trade, unit) card — everything a SkillsCard row stores."""

    trade: str  # Trade.value
    unit: str  # canonical
    sample_size: int
    org_count: int
    price_low: Decimal
    price_mid: Decimal
    price_high: Decimal
    date_from: date
    date_to: date


@dataclass
class BuildCounts:
    """The honest rebuild report: every input record is accounted for.

    Deliberately NOT frozen — the builder increments as it accounts for
    each record (the frozen value types are :class:`CardAggregate` and
    :class:`ConsentRow`)."""

    considered: int = 0
    used: int = 0
    dropped_no_consent: int = 0
    dropped_out_of_scope: int = 0
    dropped_unresolved_trade: int = 0
    dropped_unit: int = 0
    dropped_price: int = 0
    dropped_k_anonymity: int = 0

    def summary(self) -> str:
        return (
            f"considered={self.considered} used={self.used} "
            f"no_consent={self.dropped_no_consent} out_of_scope={self.dropped_out_of_scope} "
            f"unresolved_trade={self.dropped_unresolved_trade} unit={self.dropped_unit} "
            f"price={self.dropped_price} k_anonymity={self.dropped_k_anonymity}"
        )


def build_cards(
    rows: list[ConsentRow], scopes: dict[str, set[Trade]]
) -> tuple[list[CardAggregate], BuildCounts]:
    """Aggregate consented rows into anonymized cards.

    Args:
        rows: the vault records the caller fetched for consented orgs.
        scopes: per-org ACTIVE consent scope (canonical trades). Rows from
            orgs absent here are dropped (``dropped_no_consent``) — the
            builder never trusts the caller's pre-filter alone.

    Returns:
        ``(cards, counts)`` — cards sorted by (trade, unit), deterministic.
    """
    counts = BuildCounts(considered=len(rows))
    groups: dict[tuple[Trade, str], list[tuple[str, Decimal, date]]] = {}
    for row in rows:
        scope = scopes.get(row.org_id)
        if scope is None:
            counts.dropped_no_consent += 1
            continue
        trade, _rationale = resolve_trade(row.gaeb_code, row.position_text)
        if trade is None:
            counts.dropped_unresolved_trade += 1
            continue
        if trade not in scope:
            counts.dropped_out_of_scope += 1
            continue
        unit = normalize_unit(row.unit) if row.unit else None
        if unit is None:
            counts.dropped_unit += 1
            continue
        if row.price is None or row.price <= 0:
            counts.dropped_price += 1
            continue
        groups.setdefault((trade, unit), []).append((row.org_id, row.price, row.date))
        counts.used += 1

    cards: list[CardAggregate] = []
    for (trade, unit), samples in sorted(groups.items(), key=lambda kv: (kv[0][0].value, kv[0][1])):
        orgs = {org for org, _price, _date in samples}
        if len(orgs) < MIN_CARD_ORGS or len(samples) < MIN_CARD_SAMPLES:
            counts.dropped_k_anonymity += len(samples)
            continue
        prices = sorted(price for _org, price, _date in samples)
        q1, median, q3 = statistics.quantiles(prices, n=4, method="inclusive")
        cards.append(
            CardAggregate(
                trade=trade.value,
                unit=unit,
                sample_size=len(samples),
                org_count=len(orgs),
                price_low=Decimal(str(q1)).quantize(_CENT, rounding=ROUND_HALF_UP),
                price_mid=Decimal(str(median)).quantize(_CENT, rounding=ROUND_HALF_UP),
                price_high=Decimal(str(q3)).quantize(_CENT, rounding=ROUND_HALF_UP),
                date_from=min(d for _org, _p, d in samples),
                date_to=max(d for _org, _p, d in samples),
            )
        )
    return cards, counts


__all__ = ["BuildCounts", "CardAggregate", "ConsentRow", "build_cards"]
