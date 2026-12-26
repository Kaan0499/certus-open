"""Unit registry + conversion for ÖNORM A 2063 LV quantities (Wave 2a).

Error class "unit mismatches": the same trade quantity arrives as
"t" / "kg" / "to", "Std." / "h", "qm" / "m²", "cbm" / "m³". This module
provides the ÖNORM-style canonical unit alphabet plus conversion helpers for
the supplier-match / reconcile / scorer layers.

Design rules:

* Canonical units are the ÖNORM/SI spellings ("m", "m²", "m³", "kg", "h")
  plus the alphabet real Austrian LVs use: "lm" (laufende Meter), "t"
  (Tonnen), "Stk" (Stück) and "pauschal" (lump-sum, seen as "PA" in real
  sample files).
* "Rm" (Raummeter, stacked volume for firewood/timber/demolition) has its
  own canonical entry in the "volume" dimension family (like m³). 1 Rm is
  a STACKED volume — no SI factor exists (the solid-m³ content of a stack
  depends on species/stacking), so the factor stays 1.0 and Rm converts
  1:1 with m³, never across dimensions.
* ``normalize_unit`` maps German LV aliases onto the canonical unit, case-
  and trailing-dot insensitive ("Std." -> "h", "to." -> "t"). The alias
  table covers the spellings real GAEB tenders carry (eVergabe sample:
  "St", "Psch"/"psch", "Std") plus the classic long forms ("kubikmeter",
  "kilogramm", "stueck"). Unknown spellings return ``None`` — never guess.
  The GAEB day unit "d" (like "Tag") is a DELIBERATE exclusion: a working
  day has no SI factor into hours.
* ``convert_quantity`` converts within one dimension; a dimension mismatch
  or unknown unit returns ``None``. It never raises.
* Deliberately NOT in the registry: "Tag"/"Monat" (a LV "Tag" is usually a
  WORKING day — 8/10/24 h cannot be read off the unit string, so a factor
  would be a guess) and "min" (a 1/60 factor breaks exact float round-trips).
* Decimal-exact vault ingestion keeps using ``extensions/unit_conversion.py``
  (D3, vault alphabet). This float variant is the Wave-2a matcher-side
  helper; it adds the time dimension and the strict never-raise contract.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Final

#: Dimensions a canonical unit can belong to.
DIMENSIONS: Final[frozenset[str]] = frozenset(
    {"length", "area", "volume", "mass", "time", "count", "lump"}
)


@dataclass(frozen=True)
class UnitDefinition:
    """One canonical unit with its factor and physical dimension.

    ``factor`` converts 1 of this unit into the base unit of its dimension
    (kg for mass, m for length, m² for area, m³ for volume, h for time).
    """

    canonical: str
    factor: float
    dimension: str


#: Canonical ÖNORM-style unit registry (frozen view).
UNIT_REGISTRY: Final[Mapping[str, UnitDefinition]] = MappingProxyType(
    {
        "m": UnitDefinition("m", 1.0, "length"),
        "lm": UnitDefinition("lm", 1.0, "length"),
        "cm": UnitDefinition("cm", 0.01, "length"),
        "mm": UnitDefinition("mm", 0.001, "length"),
        "km": UnitDefinition("km", 1000.0, "length"),
        "m²": UnitDefinition("m²", 1.0, "area"),
        "m³": UnitDefinition("m³", 1.0, "volume"),
        "Rm": UnitDefinition("Rm", 1.0, "volume"),
        "kg": UnitDefinition("kg", 1.0, "mass"),
        "t": UnitDefinition("t", 1000.0, "mass"),
        "h": UnitDefinition("h", 1.0, "time"),
        "Stk": UnitDefinition("Stk", 1.0, "count"),
        "pauschal": UnitDefinition("pauschal", 1.0, "lump"),
    }
)

#: Lowercase LV spellings (after strip + lower + trailing-dot removal)
#: -> canonical unit. Values must exist in ``UNIT_REGISTRY``.
UNIT_ALIASES: Final[Mapping[str, str]] = MappingProxyType(
    {
        "m": "m",
        "m1": "m",
        "meter": "m",
        "lm": "lm",
        "lfm": "lm",
        "lfdm": "lm",
        "laufmeter": "lm",
        "cm": "cm",
        "mm": "mm",
        "km": "km",
        "m²": "m²",
        "m2": "m²",
        "qm": "m²",
        "qm²": "m²",
        "mb": "m²",
        "m³": "m³",
        "m3": "m³",
        "cbm": "m³",
        "kubikmeter": "m³",
        "fm": "m³",
        "fm³": "m³",
        "rm": "Rm",
        "raummeter": "Rm",
        "kg": "kg",
        "kilogramm": "kg",
        "t": "t",
        "to": "t",
        "tonne": "t",
        "tonnen": "t",
        "h": "h",
        "std": "h",
        "stunde": "h",
        "stunden": "h",
        "stk": "Stk",
        "st": "Stk",
        "stück": "Stk",
        "stueck": "Stk",
        "pc": "Stk",
        "pcs": "Stk",
        "ps": "pauschal",
        "pa": "pauschal",
        "psch": "pauschal",
        "pausch": "pauschal",
        "pauschal": "pauschal",
    }
)

__all__ = [
    "DIMENSIONS",
    "UNIT_ALIASES",
    "UNIT_REGISTRY",
    "UnitDefinition",
    "convert_quantity",
    "convertible",
    "normalize_unit",
    "unit_equivalent",
]


def normalize_unit(unit: str) -> str | None:
    """Map an LV unit spelling onto its canonical ÖNORM-style unit.

    Case-, whitespace- and trailing-dot insensitive ("Std." -> "h",
    "to." -> "t"). Returns ``None`` for unknown or empty spellings — the
    caller decides, this module never guesses.
    """
    if not unit:
        return None
    key = unit.strip().lower()
    if not key:
        return None
    return UNIT_ALIASES.get(key.rstrip("."))


def _resolve(unit: str) -> UnitDefinition | None:
    """Registry lookup through the alias table, or ``None``."""
    canonical = normalize_unit(unit)
    if canonical is None:
        return None
    return UNIT_REGISTRY.get(canonical)


def convertible(from_unit: str, to_unit: str) -> bool:
    """True when both units are known and share one physical dimension."""
    src, dst = _resolve(from_unit), _resolve(to_unit)
    return src is not None and dst is not None and src.dimension == dst.dimension


def unit_equivalent(a: str, b: str) -> bool:
    """True when both spellings resolve to the SAME physical unit.

    Same dimension AND same factor ("m" <-> "lm", "cbm" <-> "Rm"): a price
    quoted per one is a price per the other. Different scales of one
    dimension ("t" vs "kg", "km" vs "m", "cm" vs "mm") are NOT equivalent —
    D7 hard veto territory, because a price per t must never silently
    compete with a price per kg without an explicit conversion step.
    """
    ua, ub = _resolve(a), _resolve(b)
    return (
        ua is not None
        and ub is not None
        and ua.dimension == ub.dimension
        and ua.factor == ub.factor
    )


def convert_quantity(qty: float, from_unit: str, to_unit: str) -> float | None:
    """Convert a quantity between units of the same dimension.

    Returns ``None`` when either unit is unknown, the dimensions mismatch
    (t -> m), or the quantity is not a finite number. Never raises, never
    rounds beyond float arithmetic.
    """
    try:
        amount = float(qty)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(amount):
        return None
    src, dst = _resolve(from_unit), _resolve(to_unit)
    if src is None or dst is None or src.dimension != dst.dimension:
        return None
    if src.canonical == dst.canonical:
        return amount
    return amount * src.factor / dst.factor
