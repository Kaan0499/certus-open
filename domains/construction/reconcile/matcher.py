"""Quote-to-position matching logic for T06 reconciliation."""

from __future__ import annotations

from dataclasses import dataclass

from domains.construction.parser_onlv.units import unit_equivalent
from spec.contracts.supplier import QuoteLine, SupplierQuote
from spec.contracts.tender import Position, StructuredTender


@dataclass(frozen=True)
class MatchResult:
    """Result of matching a QuoteLine to a Position."""

    position: Position
    confidence: float
    match_type: str  # "exact_ref", "description_unit", "partial"
    unit_mismatch: bool = False
    quantity_mismatch: bool = False
    remarks: list[str] | None = None

    def __post_init__(self) -> None:
        if self.remarks is None:
            object.__setattr__(self, "remarks", [])


def _normalize_text(text: str) -> str:
    """Normalize text for comparison: lowercase, strip, collapse whitespace."""
    return " ".join(text.lower().split())


def _unit_compatible(unit1: str, unit2: str) -> tuple[bool, bool]:
    """Check if two units are compatible (canonical units.py registry).

    Returns (exact_match, compatible):

    * ``exact_match``: the identical case-folded spelling.
    * ``compatible``: both spellings resolve to the SAME physical unit
      (same dimension AND same factor) — alias spellings are compatible
      ("qm" vs "m2", "m²" vs "m2", "St" vs "STK", "m" vs "lm", "cbm" vs
      "Rm"), different scales of one dimension are NOT ("t" vs "kg" is a
      1000x price difference, "km" vs "m" likewise): D7 treats those as a
      unit mismatch, never as a scaled match.
    """
    u1 = unit1.strip().lower()
    u2 = unit2.strip().lower()
    if u1 == u2:
        return True, True
    return False, unit_equivalent(unit1, unit2)


def match_quote_line_to_position(
    quote_line: QuoteLine,
    tender_positions: dict[str, Position],
) -> MatchResult | None:
    """Match a single QuoteLine to a Position in the tender.

    Matching priority:
    1. Exact position_number match (if quote_line.position_number exists in tender)
    2. Returns None if no match found (confidence would be too low)

    The QuoteLine contract only carries position_number as reference; it does not
    include a free-text description for fuzzy matching. Fallback matching by
    description/unit would require additional extracted fields from T05.
    """
    # 1. Try exact position_number match
    if quote_line.position_number in tender_positions:
        position = tender_positions[quote_line.position_number]
        confidence = 1.0
        unit_mismatch = False
        quantity_mismatch = False
        remarks = []

        if quote_line.unit:
            exact_match, compatible = _unit_compatible(quote_line.unit, position.unit)
            if not exact_match:
                if compatible:
                    confidence *= 0.9
                    unit_mismatch = True
                    remarks.append(
                        f"Unit mismatch: quote '{quote_line.unit}' vs LV '{position.unit}' (compatible)"
                    )
                else:
                    confidence *= 0.5
                    unit_mismatch = True
                    remarks.append(
                        f"Unit mismatch: quote '{quote_line.unit}' vs LV '{position.unit}' (incompatible)"
                    )

        if quote_line.quantity is not None and quote_line.quantity != position.quantity:
            quantity_mismatch = True
            confidence *= 0.8
            remarks.append(
                f"Quantity mismatch: quote {quote_line.quantity} vs LV {position.quantity}"
            )

        return MatchResult(
            position=position,
            confidence=confidence,
            match_type="exact_ref",
            unit_mismatch=unit_mismatch,
            quantity_mismatch=quantity_mismatch,
            remarks=remarks,
        )

    # No fallback matching possible with current QuoteLine contract
    # (no description field available for fuzzy matching)
    return None


def match_all_quote_lines(
    quotes: list[SupplierQuote],
    tender: StructuredTender,
) -> dict[str, list[tuple[QuoteLine, MatchResult]]]:
    """Match all grounded quote lines from all quotes to tender positions.

    Returns a dict mapping position_number -> list of (QuoteLine, MatchResult)
    for all successfully matched lines.
    """
    tender_positions = {pos.position_number: pos for pos in tender.positions}
    matched: dict[str, list[tuple[QuoteLine, MatchResult]]] = {}

    for quote in quotes:
        for line in quote.grounded_lines:
            result = match_quote_line_to_position(line, tender_positions)
            if result is not None:
                pos_num = result.position.position_number
                if pos_num not in matched:
                    matched[pos_num] = []
                matched[pos_num].append((line, result))

    return matched
