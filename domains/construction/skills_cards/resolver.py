"""Skills-Karten domain: trade resolution for vault records.

A ``VaultRecord`` carries its GAEB/OENORM position number and text, but no
trade. The cards aggregate per Gewerk, so every record must first resolve to
a canonical ``Trade`` — using the SAME rules T02 packaging uses (the packager's
real LB-HB LG map and keyword rules), never a mapping invented here.

Honesty rules (deliberate, not gaps):

- Only the UNAMBIGUOUS number shape is trusted: a 5-segment OENORM number
  ``HG.OG.LG.ULG.ORD`` states its Leistungsgruppe exactly (segment 3), and
  the real LB-HB LG map (``lg_to_trade_map.json``, WS-3) decides the trade.
- Shorter codes (3-segment pilot/demo numbering, free text) do NOT agree on
  which segment is the LG — guessing one would silently mis-map trades, so
  they go straight to keyword classification on the record's own text.
- Unresolved records are EXCLUDED from cards (the packager's "unassigned"
  honesty, applied to aggregation): no record is ever forced into a trade.
"""

from __future__ import annotations

from domains.construction.packaging.packager import TradeClassifier
from spec.contracts.packaging import Trade

#: Singleton classifier — its maps/rules ARE the T02 source of truth.
_classifier = TradeClassifier()


def _lb_hb_map() -> dict[str, Trade]:
    """The real LB-HB LG → Trade map (the packager's own, not a copy)."""
    return _classifier.lg_maps.get("LB-HB", {})


def resolve_trade(gaeb_code: str | None, position_text: str) -> tuple[Trade | None, str]:
    """Resolve a vault record's trade.

    Args:
        gaeb_code: The record's position number, e.g. ``00.00.07.01.01``.
        position_text: The record's own position text (keyword fallback).

    Returns:
        ``(trade, rationale)`` — trade None when no rule matches honestly.
    """
    segments = [s for s in (gaeb_code or "").strip().split(".") if s]
    if len(segments) == 5 and all(s.isdigit() for s in segments):
        lg = segments[2]
        trade = _lb_hb_map().get(lg)
        if trade is not None:
            return trade, f"LG {lg} (LB-HB map, OENORM 5-segment number)"
    text_lower = (position_text or "").lower()
    for trade, keywords in _classifier.kw_rules:
        for kw in keywords:
            if kw in text_lower:
                return trade, f"kurztext keyword '{kw}'"
    return None, "no rule matched (number ambiguous, no keyword hit)"


__all__ = ["resolve_trade"]
