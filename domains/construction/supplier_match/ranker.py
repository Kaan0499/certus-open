"""Rank suppliers against trade packages.

Ranking order:
  1. Trade coverage — does the supplier carry the required Gewerk?
  2. Past responsiveness — historical reply rate (optional, None-safe).
  3. Past price competitiveness — historical price position (optional, None-safe).

Deterministic: the same inputs always produce the same output.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from spec.contracts.packaging import TradePackage, TradePackageSet
from spec.contracts.supplier import Supplier, SupplierMatch


@dataclass(frozen=True)
class SupplierHistory:
    """Optional historical performance data for ranking.

    Not part of the frozen Supplier contract — passed separately to the ranker.
    All fields are optional and None-safe.
    """

    past_responsiveness: float | None = field(
        default=None,
    )
    past_price_competitiveness: float | None = field(
        default=None,
    )


def _trade_coverage(supplier: Supplier, package: TradePackage) -> float:
    """1.0 if the supplier carries the package trade, 0.0 otherwise."""
    supplier_trade_values = {t.value for t in supplier.trades}
    return 1.0 if package.trade.value in supplier_trade_values else 0.0


def _rank_key(
    supplier: Supplier,
    package: TradePackage,
    history: SupplierHistory | None,
) -> tuple[float, float, float, str]:
    """Sort key: higher is better.  We negate numeric values for ascending sort,
    then use supplier_id as a stable tiebreaker."""
    coverage = _trade_coverage(supplier, package)
    responsiveness = history.past_responsiveness if history else None
    competitiveness = history.past_price_competitiveness if history else None

    # Sort descending on numeric fields; use 0.0 as sentinel for None
    # so that suppliers with known data sort before those without.
    resp_sort = responsiveness if responsiveness is not None else -1.0
    comp_sort = competitiveness if competitiveness is not None else -1.0

    return (-coverage, -resp_sort, -comp_sort, supplier.supplier_id)


def rank_suppliers_for_package(
    package: TradePackage,
    suppliers: list[Supplier],
    history: dict[str, SupplierHistory] | None = None,
) -> list[SupplierMatch]:
    """Rank suppliers for a single TradePackage.

    Only active, contactable suppliers are considered.  Returns SupplierMatch[]
    sorted best-first.  Every match carries at least one reason.
    """
    history = history or {}
    candidates = [s for s in suppliers if s.is_contactable]
    matches: list[SupplierMatch] = []

    for supplier in candidates:
        cov = _trade_coverage(supplier, package)
        h = history.get(supplier.supplier_id)

        reasons: list[str] = []
        if cov > 0:
            reasons.append(f"supplier covers trade {package.trade.value}")
        else:
            reasons.append(f"supplier does not cover trade {package.trade.value}")

        if h and h.past_responsiveness is not None:
            reasons.append(f"past responsiveness {h.past_responsiveness:.2f}")
        if h and h.past_price_competitiveness is not None:
            reasons.append(f"past price competitiveness {h.past_price_competitiveness:.2f}")

        # Score: primary = trade coverage, secondary = avg of history if available
        score_parts = [cov]
        if h:
            if h.past_responsiveness is not None:
                score_parts.append(h.past_responsiveness)
            if h.past_price_competitiveness is not None:
                score_parts.append(h.past_price_competitiveness)
        score = sum(score_parts) / len(score_parts)

        matches.append(
            SupplierMatch(
                package_id=package.package_id,
                supplier_id=supplier.supplier_id,
                score=round(score, 4),
                reasons=reasons,
            )
        )

    matches.sort(key=lambda m: _rank_key_from_match(m, suppliers, package, history))
    return matches


def _rank_key_from_match(
    match: SupplierMatch,
    suppliers: list[Supplier],
    package: TradePackage,
    history: dict[str, SupplierHistory],
) -> tuple[float, float, float, str]:
    """Reconstruct sort key from a SupplierMatch for sorting."""
    supplier = next(s for s in suppliers if s.supplier_id == match.supplier_id)
    h = history.get(match.supplier_id)
    return _rank_key(supplier, package, h)


def rank_suppliers_for_package_set(
    package_set: TradePackageSet,
    suppliers: list[Supplier],
    history: dict[str, SupplierHistory] | None = None,
) -> list[list[SupplierMatch]]:
    """Rank suppliers for every package in a TradePackageSet.

    Returns a list of SupplierMatch lists, one per package, in package order.
    """
    return [rank_suppliers_for_package(pkg, suppliers, history) for pkg in package_set.packages]


__all__ = [
    "SupplierHistory",
    "rank_suppliers_for_package",
    "rank_suppliers_for_package_set",
]
