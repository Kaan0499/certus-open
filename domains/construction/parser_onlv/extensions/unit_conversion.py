"""Unit normalization + conversion for disposal/construction positions.

Shared by the v3.1 ingestion governance (D3 ``unit-normalize`` step) and the
parser extensions (WS-5). Canonical units are the vault's storage alphabet;
aliases map real-world LV spellings onto them.

A conversion across DIMENSIONS (e.g. t -> kg) also converts the price
per-unit: ``convert_price(price, "t", "kg") = price / 1000``. Conversions
without a known factor return ``None`` and the caller flags quality (never
guess — P2).
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

CanonicalUnit = Literal["m", "m²", "m³", "kg", "t", "Stk", "lm", "Rm", "pauschal"]

#: Alias table: lowercase alias -> canonical unit.
UNIT_ALIASES: dict[str, str] = {
    "m": "m",
    "m1": "m",
    "lfm": "lm",
    "lfm.": "lm",
    "lm": "lm",
    "mb": "m²",
    "qm": "m²",
    "m2": "m²",
    "m²": "m²",
    "m3": "m³",
    "m³": "m³",
    "cbm": "m³",
    "fm": "m³",
    "fm³": "m³",
    "rm": "Rm",
    "raummeter": "Rm",
    "kg": "kg",
    "t": "t",
    "to": "t",
    "to.": "t",
    "t.": "t",
    "stk": "Stk",
    "stück": "Stk",
    "pc": "Stk",
    "ps": "pauschal",
    "pauschal": "pauschal",
    "pausch": "pauschal",
}

#: Conversion factors into the base of each dimension.
#: kg base for mass (t = 1000 kg); m base for length (lm = m); m²/m³ via m.
#: "Rm" (Raummeter) is a stacked volume — no SI factor exists, so it keeps
#: factor 1.0 and sits in the "volume" family next to m³ (1:1, never a
#: claim about the solid-m³ content of a stack).
_BASE_FACTORS: dict[str, Decimal] = {
    "m": Decimal(1),
    "lm": Decimal(1),
    "m²": Decimal(1),
    "m³": Decimal(1),
    "Rm": Decimal(1),
    "kg": Decimal(1),
    "t": Decimal(1000),
    "Stk": Decimal(1),
    "pauschal": Decimal(1),
}

#: Which base dimension a canonical unit belongs to (t and kg share one).
_DIMENSION: dict[str, str] = {
    "m": "length",
    "lm": "length",
    "m²": "area",
    "m³": "volume",
    "Rm": "volume",
    "kg": "mass",
    "t": "mass",
    "Stk": "count",
    "pauschal": "lump",
}


def normalize_unit(unit: str | None) -> str | None:
    """Map an LV unit spelling onto the canonical unit, or None if unknown."""
    if not unit:
        return None
    return UNIT_ALIASES.get(unit.strip().lower())


def convertible(from_unit: str, to_unit: str) -> bool:
    """True when a price/qty conversion factor is known."""
    f, t = normalize_unit(from_unit), normalize_unit(to_unit)
    if f is None or t is None:
        return False
    return _DIMENSION.get(f) == _DIMENSION.get(t)


def convert_quantity(qty: Decimal | float, from_unit: str, to_unit: str) -> Decimal | None:
    """Convert a quantity across known factors (same dimension only)."""
    amount = Decimal(str(qty))
    f, t = normalize_unit(from_unit), normalize_unit(to_unit)
    if f is None or t is None or not convertible(from_unit, to_unit):
        return None
    if f == t:
        return amount
    return amount * _BASE_FACTORS[f] / _BASE_FACTORS[t]


def convert_price(price: Decimal | float, from_unit: str, to_unit: str) -> Decimal | None:
    """Convert a per-unit price to the target unit's dimension.

    t -> kg: price per kg = price per t / 1000 (the factor inverts).
    """
    amount = Decimal(str(price))
    f, t = normalize_unit(from_unit), normalize_unit(to_unit)
    if f is None or t is None or not convertible(from_unit, to_unit):
        return None
    if f == t:
        return amount
    return amount / _BASE_FACTORS[f] * _BASE_FACTORS[t]


__all__ = [
    "UNIT_ALIASES",
    "CanonicalUnit",
    "convert_price",
    "convert_quantity",
    "convertible",
    "normalize_unit",
]
