"""PricedLV builder for T06 reconciliation."""

from __future__ import annotations

from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.tender import StructuredTender


def build_priced_lv(
    tender: StructuredTender,
    preisspiegel: Preisspiegel,
    source_document_id: str,
) -> tuple[PricedLV, list[str]]:
    """Build a PricedLV from a StructuredTender and a Preisspiegel.

    Returns (priced_lv, unpriced_ids):
      - priced_lv contains only positions that have a selected grounded price
      - unpriced_ids lists position numbers with no usable quote

    PricedPosition.unit_price is required (Field(...)), so unpriced positions
    cannot appear in PricedLV.positions. The caller must handle unpriced_ids.
    """
    selected_prices: dict[str, tuple[PreisspiegelRow, PreisspiegelCell]] = {}
    for row in preisspiegel.rows:
        if row.selected_supplier_id:
            cell = next((c for c in row.cells if c.supplier_id == row.selected_supplier_id), None)
            if cell and cell.unit_price is not None:
                selected_prices[row.position_number] = (row, cell)

    priced_positions: list[PricedPosition] = []
    tender_positions = {pos.position_number: pos for pos in tender.positions}

    for pos_num, (_row, cell) in selected_prices.items():
        position = tender_positions[pos_num]

        # selected_prices only records cells whose unit_price is not None
        # (see the filter above), so this price is always grounded.
        assert cell.unit_price is not None

        priced_pos = PricedPosition(
            position_number=position.position_number,
            kurztext=position.kurztext,
            quantity=position.quantity,
            unit=position.unit,
            item_type=position.item_type,
            unit_price=cell.unit_price,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id=cell.quote_id,
            source_supplier_id=cell.supplier_id,
            citation=cell.citation,
            confidence=cell.confidence,
            notes=cell.remark,
        )
        priced_positions.append(priced_pos)

    unpriced = [
        pos.position_number
        for pos in tender.positions
        if pos.position_number not in selected_prices
    ]

    if priced_positions:
        priced_lv = PricedLV(
            tender_id=tender.tender_id,
            source_document_id=source_document_id,
            currency=tender.currency,
            positions=priced_positions,
            preisspiegel_id=preisspiegel.preisspiegel_id,
            umsatzsteuer_percent=tender.umsatzsteuer_percent,
        )
    else:
        # FINDING C (fixed): zero priced positions (e.g. a no-reply tender).
        # The FROZEN PricedLV contract requires positions min_length=1, so a
        # VALIDATED empty PricedLV is impossible by construction. Build the
        # empty sentinel WITHOUT validation (model_construct) so T06 returns
        # unpriced_ids + an empty result instead of crashing with a raw
        # pydantic ValidationError. The T07 gate then blocks export via R1
        # on every mandatory position — a no-reply tender halts, it never
        # exports and never crashes.
        priced_lv = PricedLV.model_construct(
            tender_id=tender.tender_id,
            source_document_id=source_document_id,
            currency=tender.currency,
            positions=[],
            preisspiegel_id=preisspiegel.preisspiegel_id,
            umsatzsteuer_percent=tender.umsatzsteuer_percent,
        )

    return priced_lv, unpriced
