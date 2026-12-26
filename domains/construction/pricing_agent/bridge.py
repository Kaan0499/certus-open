"""Vault bridge: user-confirmed vault prices -> PricedPosition (HISTORICAL).

The pricing agent (D5-D8) suggests prices; the D4 feedback write-back lands
the human confirmation in the vault as quality flag ``user-confirmed``. This
module is the bridge from those confirmed records into the PricedLV so a
user-confirmed Eigenpreis can legitimately enter the priced offer as
``origin=HISTORICAL`` (``reviewed_by`` set, citation anchored in the vault
provenance).

Split of responsibilities (the pipeline is a pure-domain object with NO DB
session inside its methods):

- :func:`vault_fills` - PURE matching: vault records -> ``PricedPosition``
  fills. The caller fetches org-scoped rows via ``VaultRepository.candidates``
  and passes them in.
- ``Pipeline.apply_vault_fills`` (core/orchestration/pipeline.py) - applies
  the fills to the RECONCILED PricedLV.

Matching rule (strict, honest - never convert, never guess):

- ONLY records with ``user-confirmed`` in quality are considered; unconfirmed
  vault records are never used.
- The record's unit and the position unit must normalize onto the SAME
  canonical unit (units.py matcher-side registry): superscript spellings
  ("m2" vs "m²") match, an unknown spelling or a differing unit => SKIP; a
  price per t is never silently reinterpreted as a price per kg.
- Exact GAEB code match (``record.gaeb_code == position_number``) beats fuzzy
  text; fuzzy text uses rapidfuzz ``token_set_ratio`` >= 75 (same lib as
  retrieval.py).
- One fill per position (best match: code first, then score); a record is
  never reused for two positions.
- Positions without a confirmed match get NO fill - they stay unpriced.
"""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from rapidfuzz import fuzz

from db.models.vault import VaultRecord
from domains.construction.parser_onlv.units import normalize_unit
from spec.contracts.base import Citation
from spec.contracts.priced import PricedPosition, PriceOrigin
from spec.contracts.tender import Position

#: Fuzzy text-match floor (rapidfuzz token_set_ratio, 0..100).
TEXT_MATCH_THRESHOLD = 75

#: Confidence carried by a user-confirmed vault price (documented constant).
VAULT_FILL_CONFIDENCE = 0.90

#: Vault storage alphabet (unit_conversion.CanonicalUnit) and the tender unit
#: spellings both map through the SAME canonical matcher-side registry
#: (units.py), so a vault "m2" matches a position "m²" (and vice versa).
#: Never a conversion across dimensions (t vs kg stays a skip).
_CENT = Decimal("0.01")


def map_vault_unit(unit: str | None) -> str | None:
    """Map a vault unit string onto the canonical ÖNORM-style unit, or None.

    Unknown spellings return None (the record is skipped, never coerced).
    """
    if not unit:
        return None
    return normalize_unit(unit)


def vault_fills(
    unpriced: list[Position],
    records: list[VaultRecord],
    *,
    reviewed_by: str,
    tender_date: date,
    market: str = "at",
) -> list[PricedPosition]:
    """Match user-confirmed vault records onto unpriced positions.

    Returns only the fills (one per matched position, best match by
    code-then-score); positions without a confirmed match stay unpriced.
    ``reviewed_by`` is required by the FROZEN contract (a HISTORICAL price
    without it is rejected by PricedPosition's validator). ``tender_date``
    is kept in the signature for the valorization hook: the vault's effective
    price (``price_valorized``) is already valorized by the D4 write-back, so
    no re-valorization happens here. ``market`` (P1b, default "at") selects
    the regulation rows the class veto derives over.
    """
    confirmed = [
        (idx, record, map_vault_unit(record.unit))
        for idx, record in enumerate(records)
        if "user-confirmed" in (record.quality or [])
    ]
    # Hard class vetoes (veraltet etc.) still apply UNLESS the human has
    # confirmed the record - confirmation is the human's informed override
    # of the class veto (the confirm flow shows the veto first). A record
    # that is hard-vetoed WITHOUT the user-confirmed flag can never appear
    # here anyway; the re-check is a defensive invariant so the veto rules
    # stay the single source of domain truth for what is admissible.
    from domains.construction.domain_knowledge import veto as class_veto

    admissible: list[tuple[int, VaultRecord, str | None]] = []
    for idx, record, unit in confirmed:
        v = class_veto(record, tender_date, market=market)
        if v.hard and "user-confirmed" not in (record.quality or []):
            continue
        _price = record.price_valorized if record.price_valorized is not None else record.price_raw
        if _price is None or _price <= 0:
            continue  # never fill a zero/negative price, confirmed or not
        admissible.append((idx, record, unit))
    used: set[int] = set()
    fills: list[PricedPosition] = []
    for pos in unpriced:
        pos_unit = normalize_unit(pos.unit)
        # Candidate tuples carry (score-tuple, (idx, record)): the record
        # itself travels WITH the candidate, so the fill can never index
        # back into a differently-filtered list (the pre-fix bug: idx was
        # an index into ``records`` but used to look up ``confirmed``).
        candidates: list[tuple[tuple[int, float, int], tuple[int, VaultRecord]]] = []
        for idx, record, unit in admissible:
            # Canonical comparison on BOTH sides: vault "m2" matches a
            # position "m²"; an unmappable POSITION unit (pos_unit None) or
            # a differing canonical unit => skip, never coerce.
            if idx in used or unit is None or pos_unit is None or unit != pos_unit:
                continue
            code_match = record.gaeb_code == pos.position_number
            text_score = float(
                fuzz.token_set_ratio(pos.kurztext.lower(), record.position_text.lower())
            )
            if not code_match and text_score < TEXT_MATCH_THRESHOLD:
                continue
            # Deterministic tie-break: code > score > record date (newest
            # wins), never raw DB row order.
            candidates.append(
                (
                    (
                        1 if code_match else 0,
                        text_score,
                        record.date.toordinal(),
                    ),
                    (idx, record),
                )
            )
        if not candidates:
            continue
        _, (idx, record) = max(candidates, key=lambda c: c[0])
        used.add(idx)
        fills.append(_vault_priced_position(pos, record, reviewed_by=reviewed_by))
    return fills


def _vault_priced_position(
    pos: Position, record: VaultRecord, *, reviewed_by: str
) -> PricedPosition:
    """Build the HISTORICAL PricedPosition for one confirmed vault match."""
    price = record.price_valorized if record.price_valorized is not None else record.price_raw
    provenance = record.provenance or {}
    page = provenance.get("page")
    line = provenance.get("line")
    return PricedPosition(
        position_number=pos.position_number,
        kurztext=pos.kurztext,
        quantity=pos.quantity,
        unit=pos.unit,
        item_type=pos.item_type,
        unit_price=price.quantize(_CENT, rounding=ROUND_HALF_UP),
        origin=PriceOrigin.HISTORICAL,
        reviewed_by=reviewed_by,
        citation=Citation(
            source_document_id=provenance.get("doc") or "vault",
            clause=f"S. {page}, Zeile {line}" if page is not None and line is not None else None,
            snippet=record.position_text[:2000],
        ),
        confidence=VAULT_FILL_CONFIDENCE,
        notes=f"vault bridge: user-confirmed Eigenpreis {record.id}",
    )


__all__ = ["TEXT_MATCH_THRESHOLD", "VAULT_FILL_CONFIDENCE", "map_vault_unit", "vault_fills"]
