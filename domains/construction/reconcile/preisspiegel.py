"""Preisspiegel builder for T06 reconciliation."""

from __future__ import annotations

from decimal import Decimal

from domains.construction.parser_onlv.units import unit_equivalent
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
)
from spec.contracts.supplier import QuoteLine, SupplierQuote
from spec.contracts.tender import StructuredTender

from .matcher import MatchResult, match_all_quote_lines

#: Orchestrator Task B (post-correction decision): a cell whose confidence is
#: below this threshold is flagged for MANDATORY human confirmation and is
#: NEVER auto-selected as the winning price. Description-only matches (no
#: position number in the source line) are capped below this in T05
#: (DESCRIPTION_ONLY_CONFIDENCE_CAP = 0.6), so the cap and this gate always
#: agree: description-only lines can never win silently.
AUTO_SELECT_CONFIDENCE_THRESHOLD = 0.75


def _unit_veto(quote_unit: str | None, lv_unit: str) -> bool:
    """D7 hard veto: may this quote unit ever win against the LV unit?

    True (veto) when the quote states NO unit or a unit that is NOT the
    same physical unit as the LV unit — the ARCHITECTURE_v3.1 D7 rule
    "unit mismatch => force flag". Never guesses: an unknown spelling only
    passes when it is the identical case-folded LV spelling (zero
    deviation evidence); alias spellings of one physical unit ("qm" vs
    "m2", "cbm" vs "Rm", "m" vs "lm") pass. Different SCALES of one
    dimension are a veto ("t" vs "kg", "km" vs "m"): a price per tonne
    must never silently compete with a price per kilogram — there is no
    conversion step in the preisspiegel, so the scale gap is a mismatch.
    """
    if not quote_unit:
        return True
    if quote_unit.strip().lower() == lv_unit.strip().lower():
        return False
    return not unit_equivalent(quote_unit, lv_unit)


def _cell_unit_price(c: PreisspiegelCell) -> Decimal:
    """Price key for ``min``.

    Only cells whose ``unit_price`` is not None are passed here (the callers
    filter on that invariant), so the assert documents a genuine guarantee
    rather than masking a missing check.
    """
    assert c.unit_price is not None
    return c.unit_price


def build_preisspiegel(
    tender: StructuredTender,
    quotes: list[SupplierQuote],
    tender_id: str,
    package_ids: list[str] | None = None,
) -> Preisspiegel:
    """Build a Preisspiegel from a StructuredTender and a list of SupplierQuotes.

    For each position in the tender, creates a PreisspiegelRow with cells for each
    supplier that quoted that position. Cells are sorted by unit_price (cheapest first).
    Only grounded quote lines are included.

    Positions with no usable quote are added to gaps.
    """
    # Match all grounded quote lines to positions
    matched = match_all_quote_lines(quotes, tender)

    # Collect all supplier IDs that have at least one grounded line
    supplier_ids = list({quote.supplier_id for quote in quotes if quote.grounded_lines})

    rows: list[PreisspiegelRow] = []
    gaps: list[str] = []

    for position in tender.positions:
        pos_num = position.position_number
        matched_lines = matched.get(pos_num, [])

        if not matched_lines:
            gaps.append(pos_num)
            # Still create a row with empty cells for completeness
            row = PreisspiegelRow(
                position_number=pos_num,
                quantity=position.quantity,
                unit=position.unit,
                cells=[],
                selected_supplier_id=None,
                selection_rationale=None,
            )
            rows.append(row)
            continue

        # Build cells for this position, EXACTLY one per supplier: group the
        # matched lines by their resolved supplier_id first. A supplier can
        # match several lines for the same position (two quotes carrying the
        # same supplier_id), while PreisspiegelRow allows only one cell per
        # supplier.
        groups: dict[str, list[tuple[QuoteLine, MatchResult, SupplierQuote]]] = {}
        for quote_line, match_result in matched_lines:
            # Find the supplier quote this line came from
            supplier_quote = next(q for q in quotes if any(line is quote_line for line in q.lines))
            groups.setdefault(supplier_quote.supplier_id, []).append(
                (quote_line, match_result, supplier_quote)
            )

        cells: list[PreisspiegelCell] = []
        unit_vetoed: set[str] = set()
        for supplier_id, group in groups.items():
            # Representative line = highest effective confidence
            # min(match_result.confidence, quote_line.confidence); a tie goes
            # to the lowest unit_price, then to the first in matched order
            # (``min`` keeps the first element on a tie). The cell confidence
            # is the MINIMUM effective confidence of the whole group, so a
            # duplicate line can never inflate auto-selection: a group with a
            # below-threshold line stays below
            # AUTO_SELECT_CONFIDENCE_THRESHOLD. The T05 description-only cap
            # (0.6) therefore survives the merge exactly as for a single line.
            # None-safe key: a line without a price must never be compared
            # against a Decimal (TypeError) and must lose the tie-break to a
            # priced line, so a duplicate without a price can never displace
            # the priced quote of the same supplier.
            rep_line, rep_match, rep_quote = min(
                group,
                key=lambda item: (
                    -min(item[1].confidence, item[0].confidence),
                    item[0].unit_price is None,
                    (item[0].unit_price if item[0].unit_price is not None else Decimal("Infinity")),
                ),
            )
            cell_conf = min(min(line.confidence, result.confidence) for line, result, _ in group)

            remarks = list(rep_match.remarks or [])
            if rep_line.remark:
                remarks.append(rep_line.remark)
            # D7 hard veto warning: a quote without a restated unit can never
            # verify its unit against the LV unit — the estimator must see it.
            # (A stated but non-equivalent unit, i.e. a different dimension
            # or a different scale like t vs kg, already carries the
            # matcher's "(incompatible)" remark.)
            if _unit_veto(rep_line.unit, position.unit):
                unit_vetoed.add(supplier_id)
                if not rep_line.unit:
                    remarks.append(f"Unit mismatch: quote states no unit vs LV '{position.unit}'")
            remark = "; ".join(remarks) if remarks else None
            if remark and len(remark) > 900:
                # Validated assignment: leave room for the outlier suffix.
                remark = remark[:900].rstrip()
            if len(group) > 1:
                merge_note = f"{len(group)} Angebotszeilen fuer diese Position zusammengefuehrt"
                prices = sorted(
                    p for p in {line.unit_price for line, _, _ in group} if p is not None
                )
                if len(prices) > 1:
                    merge_note += f" (Preise: {', '.join(str(p) for p in prices)} EUR)"
                merge_note = merge_note[:1000]
                if remark:
                    # Reserve headroom for the later outlier suffix
                    # ("; Flagged as outlier (>2x median)"): remark assignment
                    # is validated, so an over-long remark would RAISE, not
                    # merely truncate.
                    room = 900 - len(merge_note) - 2
                    base = remark[:room].rstrip() if room > 0 else ""
                    remark = f"{base}; {merge_note}" if base else merge_note
                else:
                    remark = merge_note

            cell = PreisspiegelCell(
                supplier_id=supplier_id,
                quote_id=rep_quote.quote_id,
                unit_price=rep_line.unit_price,
                confidence=cell_conf,
                citation=rep_line.citation,
                is_outlier=False,  # Will be set after all cells created
                remark=remark,
            )
            cells.append(cell)

        # Sort cells by unit_price (cheapest first), None prices at the end
        cells.sort(key=lambda c: (c.unit_price is None, c.unit_price or Decimal("Infinity")))

        # Flag outliers: price > 2x median of quoted prices
        quoted_prices = [c.unit_price for c in cells if c.unit_price is not None]
        if len(quoted_prices) >= 3:
            sorted_prices = sorted(quoted_prices)
            median = sorted_prices[len(sorted_prices) // 2]
            for cell in cells:
                if cell.unit_price is not None and cell.unit_price > median * 2:
                    cell.is_outlier = True
                    if cell.remark:
                        cell.remark += "; Flagged as outlier (>2x median)"
                    else:
                        cell.remark = "Flagged as outlier (>2x median)"

        # Select cheapest grounded price by default (machine proposal) - but
        # only when that cell clears BOTH hard gates (orchestrator Task B +
        # D7): the auto-select confidence gate AND the unit-compatibility
        # veto. A below-threshold or unit-mismatched cell is never
        # auto-selected; it stays visible for the human reviewer, and the
        # rationale names the review requirement.
        selected_supplier_id = None
        selection_rationale = None
        priced_cells = [c for c in cells if c.unit_price is not None]
        cheapest_cell = min(priced_cells, key=_cell_unit_price) if priced_cells else None
        if cheapest_cell:
            if cheapest_cell.supplier_id in unit_vetoed:
                selection_rationale = (
                    f"Cheapest offer ({cheapest_cell.unit_price}) fails the "
                    f"unit compatibility check (D7 hard veto); "
                    f"human confirmation required"
                )
            elif cheapest_cell.confidence < AUTO_SELECT_CONFIDENCE_THRESHOLD:
                selection_rationale = (
                    f"Cheapest offer ({cheapest_cell.unit_price}) is below the "
                    f"auto-select confidence threshold "
                    f"({AUTO_SELECT_CONFIDENCE_THRESHOLD:.2f}); human confirmation required"
                )
            else:
                selected_supplier_id = cheapest_cell.supplier_id
                selection_rationale = "Cheapest grounded offer (machine proposal)"

        row = PreisspiegelRow(
            position_number=pos_num,
            quantity=position.quantity,
            unit=position.unit,
            cells=cells,
            selected_supplier_id=selected_supplier_id,
            selection_rationale=selection_rationale,
        )
        rows.append(row)

    return Preisspiegel(
        tender_id=tender_id,
        package_ids=package_ids or [],
        supplier_ids=supplier_ids,
        currency=tender.currency,
        rows=rows,
        gaps=gaps,
    )


def select_price_for_position(
    row: PreisspiegelRow,
    supplier_id: str,
    rationale: str,
) -> PreisspiegelRow:
    """Create a new row with the selected supplier updated (for human review in T09)."""
    if supplier_id not in [c.supplier_id for c in row.cells]:
        raise ValueError(f"Supplier {supplier_id} not in row for position {row.position_number}")

    return PreisspiegelRow(
        position_number=row.position_number,
        quantity=row.quantity,
        unit=row.unit,
        cells=row.cells,
        selected_supplier_id=supplier_id,
        selection_rationale=rationale,
    )
