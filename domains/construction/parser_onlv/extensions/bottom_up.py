"""Bottom-up cost estimation skeleton (WS-5).

For a position WITHOUT a usable vault/RFQ price (cold start, D9), a bottom-
up estimate sums its cost components (qty * unit cost each) and applies
overhead + margin factors. Skeleton scope: the factor defaults are 1.0
(identity) and the factor SOURCES are open decisions — the point of this
module is the tested arithmetic contract, not calibrated constants.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal


@dataclass
class CostComponent:
    """One bottom-up component: quantity times unit cost."""

    qty: Decimal | float | str
    unit_cost: Decimal | float | str

    def total(self) -> Decimal:
        return (Decimal(str(self.qty)) * Decimal(str(self.unit_cost))).quantize(Decimal("0.0001"))


def estimate_bottom_up(
    components: list[CostComponent],
    *,
    overhead: float = 1.0,
    margin: float = 1.0,
) -> Decimal:
    """Sum qty*unit_cost over components, then apply the factor chain.

    Raises ValueError on an empty component list — an "estimate" without
    components would be a guess (P2: never guess).
    """
    if not components:
        raise ValueError("bottom-up estimate requires at least one cost component")
    total = sum((c.total() for c in components), Decimal(0))
    adjusted = total * Decimal(str(overhead)) * Decimal(str(margin))
    return adjusted.quantize(Decimal("0.0001"))


__all__ = ["CostComponent", "estimate_bottom_up"]
