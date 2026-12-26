"""Price-range helpers (Wave 1): contract range + data-confidence derivation.

``price_range`` maps an entry onto the frozen ``AtlasRange`` contract;
``derive_confidence`` re-derives the data-confidence bucket from the entry's
own numbers instead of trusting the fixture label:

- HIGH when the entry states a genuine component split (at least two of
  labor/material/equipment — a single-component entry rebuilds the mid
  trivially and proves nothing), the split rebuilds the stated mid within
  ``COMPONENT_TOLERANCE``, AND the low/high spread is tight
  (``SPREAD_TOLERANCE`` — a tight range means a well-populated reference
  position, not a one-off estimate);
- MEDIUM otherwise (no components to check counts as not rebuildable).
"""

from __future__ import annotations

from decimal import Decimal

from domains.construction.pricing_atlas.loader import AtlasEntry
from spec.contracts.pricing_reference import AtlasRange

#: Relative deviation of the stated component sum vs price_mid at or below
#: which the split "rebuilds" the stated price.
COMPONENT_TOLERANCE = Decimal("0.05")

#: (price_high - price_low) / price_mid at or below this = tight spread.
#: 0.55 tolerates roughly a quarter of the mid in each direction; a one-bucket
#: entry (e.g. material-only) stays MEDIUM regardless of its spread.
SPREAD_TOLERANCE = Decimal("0.55")


def _component_total(entry: AtlasEntry) -> tuple[Decimal | None, int]:
    """(sum of stated components, how many are stated)."""
    stated = [c for c in (entry.labor, entry.material, entry.equipment) if c is not None]
    if not stated:
        return None, 0
    return sum(stated, Decimal(0)), len(stated)


def derive_confidence(entry: AtlasEntry) -> str:
    """HIGH when a genuine split rebuilds the mid and the spread is tight; else MEDIUM."""
    if entry.price_mid is None:
        return "MEDIUM"
    total, stated = _component_total(entry)
    rebuilds = (
        stated >= 2  # a one-bucket "split" rebuilds trivially — not evidence
        and total is not None
        and abs(total - entry.price_mid) <= entry.price_mid * COMPONENT_TOLERANCE
    )
    tight = True
    if entry.price_low is not None and entry.price_high is not None:
        spread = (entry.price_high - entry.price_low) / entry.price_mid
        tight = spread <= SPREAD_TOLERANCE
    return "HIGH" if rebuilds and tight else "MEDIUM"


def price_range(entry: AtlasEntry) -> AtlasRange:
    """The frozen-contract range; missing bounds fall back to the mid."""
    if entry.price_mid is None:
        raise ValueError(f"atlas {entry.atlas_code}: no price_mid — cannot build a range")
    low = entry.price_low if entry.price_low is not None else entry.price_mid
    high = entry.price_high if entry.price_high is not None else entry.price_mid
    return AtlasRange(low=low, mid=entry.price_mid, high=high)


__all__ = ["COMPONENT_TOLERANCE", "SPREAD_TOLERANCE", "derive_confidence", "price_range"]
