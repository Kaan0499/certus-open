"""T06 reconciliation tests - Preisspiegel and PricedLV builders."""

from __future__ import annotations

from decimal import Decimal

from domains.construction.reconcile.matcher import (
    _unit_compatible,
    match_all_quote_lines,
    match_quote_line_to_position,
)
from domains.construction.reconcile.preisspiegel import build_preisspiegel
from domains.construction.reconcile.priced_lv import build_priced_lv
from spec.contracts.base import Citation, Quantity
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import QuoteLine, QuoteStatus, SupplierQuote
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Fixtures: minimal StructuredTender
# ---------------------------------------------------------------------------


def _make_hierarchy() -> Hierarchy:
    return Hierarchy(
        nodes=[
            HierarchyNode(level=HierarchyLevel.HAUPTGRUPPE, path=("01",), bezeichnung="Rohbau"),
            HierarchyNode(
                level=HierarchyLevel.OBERGRUPPE, path=("01", "01"), bezeichnung="Erdarbeiten"
            ),
            HierarchyNode(
                level=HierarchyLevel.LEISTUNGSGRUPPE, path=("01", "01", "01"), bezeichnung="Aushub"
            ),
            HierarchyNode(
                level=HierarchyLevel.UNTERLEISTUNGSGRUPPE,
                path=("01", "01", "01", "01"),
                bezeichnung="Boden",
            ),
        ]
    )


def _pos(
    nr: str = "01",
    text: str = "Erdarbeiten",
    qty: str = "100.000",
    unit: str = "m3",
    item_type: ItemType = ItemType.GRUNDPOSITION,
    index: str = "A",
) -> Position:
    return Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal=nr,
        index=index,
        kurztext=text,
        quantity=Quantity(qty),
        unit=unit,
        item_type=item_type,
    )


def _tender() -> StructuredTender:
    return StructuredTender(
        tender_id="tnd_test01",
        title="Test Bauvorhaben",
        source_document_id="doc_onlv_001",
        hierarchy=_make_hierarchy(),
        positions=[
            _pos("01", "Erdarbeiten", "100.000", "m3", index="A"),
            _pos("02", "Beton C25/30", "50.000", "m3", index="B"),
            _pos(
                "03", "Stahl armiert", "10.000", "t", index="C", item_type=ItemType.EVENTUALPOSITION
            ),
        ],
    )


# ---------------------------------------------------------------------------
# Fixtures: SupplierQuotes
# ---------------------------------------------------------------------------


def _citation(page: int = 1, clause: str = "pos.1.1") -> Citation:
    return Citation(source_document_id="doc_reply_001", page=page, clause=clause)


def _quote(supplier_id: str, lines: list[QuoteLine], quote_id: str = "qte_001") -> SupplierQuote:
    return SupplierQuote(
        quote_id=quote_id,
        request_id="req_001",
        token="x" * 32,
        tender_id="tnd_test01",
        package_id="pkg_001",
        supplier_id=supplier_id,
        status=QuoteStatus.PARSED,
        source_document_id="doc_reply_001",
        lines=lines,
    )


_SENTINEL = object()


def _line(
    pos: str,
    unit_price: str,
    unit: str = "m3",
    qty: str = "100.000",
    citation: object = _SENTINEL,
    confidence: float = 0.95,
) -> QuoteLine:
    return QuoteLine(
        position_number=pos,
        unit_price=Decimal(unit_price),
        quantity=Quantity(qty) if qty else None,
        unit=unit,
        confidence=confidence,
        citation=_citation() if citation is _SENTINEL else citation,
    )


def _tender_m2() -> StructuredTender:
    """A one-area-position tender for the D7 unit-veto tests (m2 + m)."""
    return StructuredTender(
        tender_id="tnd_test02",
        title="Test Unit Veto",
        source_document_id="doc_onlv_002",
        hierarchy=_make_hierarchy(),
        positions=[
            _pos("01", "Pflaster verlegen", "120.000", "m2", index="A"),
            _pos("02", "Randsteine setzen", "45.000", "m", index="B"),
        ],
    )


# ---------------------------------------------------------------------------
# Matcher tests
# ---------------------------------------------------------------------------


class TestUnitCompatible:
    def test_exact_match(self):
        assert _unit_compatible("m3", "m3") == (True, True)

    def test_compatible_m2(self):
        exact, compat = _unit_compatible("qm", "m2")
        assert not exact
        assert compat

    def test_incompatible(self):
        exact, compat = _unit_compatible("m3", "kg")
        assert not exact
        assert not compat

    def test_m_vs_m2_incompatible(self):
        """The pilot bug: meters priced as square meters must be a hard
        mismatch (length vs area), never a soft penalty-only 'compatible'."""
        exact, compat = _unit_compatible("m", "m²")
        assert not exact
        assert not compat
        exact, compat = _unit_compatible("m", "m2")
        assert not exact
        assert not compat
        exact, compat = _unit_compatible("m²", "m3")
        assert not exact
        assert not compat

    def test_superscript_spellings_compatible(self):
        """Superscript m²/m³ and ASCII m2/m3 are the same canonical unit."""
        exact, compat = _unit_compatible("m²", "m2")
        assert not exact
        assert compat
        exact, compat = _unit_compatible("m³", "m3")
        assert not exact
        assert compat

    def test_case_insensitive(self):
        exact, compat = _unit_compatible("STK", "stk")
        assert exact
        assert compat
        exact, compat = _unit_compatible("Stk", "STK")
        assert exact
        assert compat

    def test_registry_alias_coverage(self):
        """Aliases beyond the old hand-rolled table resolve through the
        canonical registry (units.py)."""
        for pair in (
            ("St", "STK"),
            ("Psch", "PA"),
            ("Std", "h"),
            ("kubikmeter", "m³"),
            ("cbm", "m³"),
            ("to", "t"),
        ):
            exact, compat = _unit_compatible(*pair)
            assert compat, pair
            if pair[0].lower() != pair[1].lower():
                assert not exact, pair

    def test_unknown_spelling_incompatible(self):
        """Never guess: unknown spellings are never 'compatible'."""
        exact, compat = _unit_compatible("Sackmeter", "m3")
        assert not exact
        assert not compat

    def test_same_dimension_different_scale_incompatible(self):
        """F1 regression: different SCALES of one dimension are a mismatch.
        A price per t must never be 'compatible' with a price per kg (the
        1000x scale gap is exactly the silent price corruption D7 vetoes):
        no conversion happens anywhere in the reconcile path, so scale
        equality is part of unit equivalence."""
        for pair in (
            ("t", "kg"),
            ("kg", "t"),
            ("to", "kg"),
            ("km", "m"),
            ("m", "km"),
            ("cm", "mm"),
            ("mm", "cm"),
        ):
            exact, compat = _unit_compatible(*pair)
            assert not exact, pair
            assert not compat, pair

    def test_same_physical_unit_compatible(self):
        """Same dimension AND same factor = same physical unit, alias
        spellings included: linear meters are meters, a stacked Raummeter
        is a cubic meter (1:1 by registry design)."""
        for pair in (
            ("m", "lm"),
            ("lfm", "m"),
            ("cbm", "Rm"),
            ("fm", "Rm"),
        ):
            exact, compat = _unit_compatible(*pair)
            assert compat, pair
            if pair[0].lower() != pair[1].lower():
                assert not exact, pair


class TestMatchQuoteLine:
    def test_exact_ref_match(self):
        tender = _tender()
        tender_positions = {p.position_number: p for p in tender.positions}
        line = _line("01.01.01.01.01A", "85.00", "m3")
        result = match_quote_line_to_position(line, tender_positions)
        assert result is not None
        assert result.match_type == "exact_ref"
        assert result.confidence == 1.0
        assert not result.unit_mismatch

    def test_no_match_returns_none(self):
        tender = _tender()
        tender_positions = {p.position_number: p for p in tender.positions}
        line = _line("99.99.99.99.99X", "100.00", "m3")
        result = match_quote_line_to_position(line, tender_positions)
        assert result is None

    def test_unit_mismatch_flagged(self):
        tender = _tender()
        tender_positions = {p.position_number: p for p in tender.positions}
        line = _line("01.01.01.01.01A", "85.00", "kg")
        result = match_quote_line_to_position(line, tender_positions)
        assert result is not None
        assert result.unit_mismatch is True
        assert result.confidence < 1.0

    def test_quantity_mismatch_flagged(self):
        tender = _tender()
        tender_positions = {p.position_number: p for p in tender.positions}
        line = _line("01.01.01.01.01A", "85.00", "m3", qty="200.000")
        result = match_quote_line_to_position(line, tender_positions)
        assert result is not None
        assert result.quantity_mismatch is True


class TestMatchAllQuoteLines:
    def test_multiple_suppliers(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "90.00")], "qte_b")
        matched = match_all_quote_lines([q1, q2], tender)
        assert "01.01.01.01.01A" in matched
        assert len(matched["01.01.01.01.01A"]) == 2

    def test_ungrounded_excluded(self):
        tender = _tender()
        # SupplierQuote rejects duplicate position_numbers in lines, so we test
        # with a quote that only has an ungrounded line (no citation)
        ungrounded = _line("01.01.01.01.01A", "90.00", citation=None)
        q = _quote("sup_a", [ungrounded], "qte_u")
        matched = match_all_quote_lines([q], tender)
        # Ungrounded lines are filtered by quote.grounded_lines, so nothing matched
        assert matched.get("01.01.01.01.01A", []) == []


# ---------------------------------------------------------------------------
# Preisspiegel tests
# ---------------------------------------------------------------------------


class TestBuildPreisspiegel:
    def test_basic_build(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "90.00")], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        assert isinstance(ps, Preisspiegel)
        assert len(ps.rows) == 3  # 3 positions in tender

    def test_cheapest_first(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "100.00")], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "80.00")], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.cells[0].unit_price == Decimal("80.00")
        assert row.cells[1].unit_price == Decimal("100.00")

    def test_unpriced_in_gaps(self):
        tender = _tender()
        # Only quote for pos 1, not pos 2 or 3
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        assert "01.01.01.01.02B" in ps.gaps
        assert "01.01.01.01.03C" in ps.gaps

    def test_selected_supplier_uses_cheapest(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "100.00")], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "80.00")], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id == "sup_b"

    def test_low_confidence_cheapest_never_auto_selected(self):
        """Orchestrator Task B: a description-only match (capped to 0.6 in
        T05) is below the auto-select confidence gate (0.75) and must NOT be
        auto-selected as the winning price, even when it is the cheapest. It
        stays visible for the human reviewer and the rationale names the
        requirement."""
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00", confidence=0.6)], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "90.00", confidence=0.95)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id is None
        assert row.selection_rationale and "human confirmation" in row.selection_rationale
        # the low-confidence cell is still visible and flagged, never dropped
        cell_a = next(c for c in row.cells if c.supplier_id == "sup_a")
        assert cell_a.unit_price == Decimal("80.00")
        assert cell_a.confidence == 0.6

    def test_full_confidence_cheapest_still_auto_selected(self):
        """The gate is a floor, not a ceiling: an explicit-number match above
        the threshold auto-selects exactly as before."""
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00", confidence=0.95)], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "90.00", confidence=0.6)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id == "sup_a"
        assert row.selection_rationale == "Cheapest grounded offer (machine proposal)"

    def test_cell_confidence_is_min_of_matcher_and_line(self):
        """The T05 description-only penalty must survive into the cell: a
        QuoteLine capped at 0.6 must not re-inflate to the matcher's 1.0."""
        tender = _tender()
        desc_line = _line("01.01.01.01.01A", "80.00", confidence=0.6)
        desc_line.remark = (  # what T05 appends for a description-only match
            "Beschreibung-basierte Zuordnung ohne Positionsnummer; "
            "menschliche Bestaetigung erforderlich"
        )
        q1 = _quote("sup_a", [desc_line], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        cell = row.cells[0]
        assert cell.confidence == 0.6
        assert cell.remark and "Beschreibung-basierte Zuordnung" in cell.remark

    def test_none_selection_row_flows_to_unpriced_never_silently_picked(self):
        """Reviewer hardening: a row whose cheapest cell is below the
        auto-select gate (selected_supplier_id=None) must NOT be silently
        priced downstream. build_priced_lv keys off selected_supplier_id, so
        the position lands in unpriced for the human reviewer - the machine
        never picks a description-only price as the winning offer."""
        tender = _tender()
        # pos 1 is quoted description-only (capped at 0.6 -> no auto-select);
        # pos 2 has a full-confidence quote and must be the only priced row.
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00", confidence=0.6)], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.02B", "90.00", confidence=0.95)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id is None
        # build_priced_lv must not carry the description-only price forward
        plv, unpriced = build_priced_lv(tender, ps, "doc_onlv_001")
        assert [p.position_number for p in plv.positions] == ["01.01.01.01.02B"]
        assert "01.01.01.01.01A" in unpriced

    def test_duplicate_supplier_lines_merge_to_one_cell(self):
        """A supplier with two matched lines for the same position (two quotes
        carrying the same supplier_id) must yield exactly ONE cell - the frozen
        PreisspiegelRow rejects a supplier appearing twice for one position
        (the live 500). The representative is the highest-confidence line; the
        merged confidence is the group MINIMUM and the remark documents the
        merge including the differing prices."""
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "12.50", confidence=0.95)], "qte_a1")
        q2 = _quote("sup_a", [_line("01.01.01.01.01A", "13.00", confidence=0.60)], "qte_a2")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert len(row.cells) == 1
        cell = row.cells[0]
        assert cell.supplier_id == "sup_a"
        assert cell.unit_price == Decimal("12.50")  # representative line wins
        assert cell.confidence == 0.60  # min over the group, never inflated
        assert cell.remark is not None
        assert "2 Angebotszeilen fuer diese Position zusammengefuehrt" in cell.remark
        assert "Preise: 12.50, 13.00 EUR" in cell.remark
        # A duplicate below the auto-select gate must never be auto-selected
        assert row.selected_supplier_id is None

    def test_merge_remark_stays_within_contract_limit(self):
        """A long base remark plus the merge note must still fit the frozen
        1000-char PreisspiegelCell limit (validated assignment would RAISE)."""
        tender = _tender()
        long_remark = "Zusatzbedingung: Abtransport nur nach schriftlicher Freigabe. " * 18
        assert len(long_remark) > 900
        q1 = _quote(
            "sup_a",
            [
                QuoteLine(
                    position_number="01.01.01.01.01A",
                    unit_price=Decimal("12.50"),
                    unit="m3",
                    confidence=0.95,
                    citation=_citation(),
                    remark=long_remark,
                )
            ],
            "qte_a1",
        )
        q2 = _quote("sup_a", [_line("01.01.01.01.01A", "13.00", confidence=0.90)], "qte_a2")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test01")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert len(row.cells) == 1
        assert row.cells[0].remark is not None
        assert len(row.cells[0].remark) <= 1000
        assert "zusammengefuehrt" in row.cells[0].remark


class TestD7UnitVeto:
    """ARCHITECTURE_v3.1 D7: a unit mismatch is a HARD veto. A quote cell
    whose stated unit is missing or not convertible to the LV position's unit
    is NEVER auto-selected — but it stays visible in the matrix so the
    estimator sees the (m²-) offer and confirms manually."""

    POS = "01.01.01.01.01A"  # m2 position of _tender_m2

    def test_incompatible_unit_cell_visible_never_auto_selected(self):
        """(a) an m-offer on an m² position is visible, carries the warning,
        and can never win — even when it is the cheapest."""
        tender = _tender_m2()
        q1 = _quote("sup_a", [_line(self.POS, "1.00", unit="m", qty=None)], "qte_a")
        q2 = _quote("sup_b", [_line(self.POS, "9.00", unit="m2", qty=None)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == self.POS)
        # the m-offer stays in the matrix for the estimator ...
        cell_a = next(c for c in row.cells if c.supplier_id == "sup_a")
        assert cell_a.unit_price == Decimal("1.00")
        assert cell_a.remark and "(incompatible)" in cell_a.remark
        # ... but nothing is auto-selected while the cheapest offer is vetoed
        assert row.selected_supplier_id is None
        assert "D7" in (row.selection_rationale or "")
        assert "human confirmation" in (row.selection_rationale or "")

    def test_incompatible_unit_only_quote_never_auto_selected(self):
        tender = _tender_m2()
        q1 = _quote("sup_a", [_line(self.POS, "8.50", unit="m", qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == self.POS)
        assert row.cells[0].unit_price == Decimal("8.50")
        assert row.selected_supplier_id is None
        assert "unit compatibility" in (row.selection_rationale or "")

    def test_missing_unit_cell_visible_never_auto_selected(self):
        """A quote that restates no unit can never verify compatibility —
        visible, warned, never auto-selected (D7)."""
        tender = _tender_m2()
        q1 = _quote("sup_a", [_line(self.POS, "8.00", unit=None, qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == self.POS)
        cell = row.cells[0]
        assert cell.unit_price == Decimal("8.00")
        assert cell.remark and "states no unit" in cell.remark
        assert "LV 'm2'" in cell.remark
        assert row.selected_supplier_id is None
        assert "unit compatibility" in (row.selection_rationale or "")

    def test_compatible_after_normalization_cell_can_be_selected(self):
        """(b) a 'qm' offer on an m2 position is the same canonical unit —
        spelling deviation is remarked, but the offer CAN win."""
        tender = _tender_m2()
        q1 = _quote("sup_a", [_line(self.POS, "9.00", unit="qm", qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == self.POS)
        cell = row.cells[0]
        assert cell.remark and "(compatible)" in cell.remark
        assert row.selected_supplier_id == "sup_a"
        assert row.selection_rationale == "Cheapest grounded offer (machine proposal)"

    def test_superscript_unit_cell_can_be_selected(self):
        """A superscript m² offer on an ASCII m2 position is the same
        canonical unit — selectable."""
        tender = _tender_m2()
        q1 = _quote("sup_a", [_line(self.POS, "9.00", unit="m²", qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == self.POS)
        assert row.selected_supplier_id == "sup_a"

    def test_identical_unknown_spelling_not_vetoed(self):
        """Never-guess fallback: when the supplier echoes an LV unit spelling
        the registry does not know, there is no deviation evidence — no
        veto, the human review surface stays usable."""
        tender = StructuredTender(
            tender_id="tnd_test02",
            title="Test Unit Veto",
            source_document_id="doc_onlv_002",
            hierarchy=_make_hierarchy(),
            positions=[_pos("01", "Unbekannte Einheit", "10.000", "XX", index="A")],
        )
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "8.00", unit="xx", qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id == "sup_a"

    def test_same_dimension_different_scale_vetoed(self):
        """F1 regression: a per-t offer on a per-kg LV position must be a
        HARD veto (visible, never auto-selected) — the 1000x scale gap is
        silent price corruption, exactly what D7 exists to prevent. The
        per-t offer is the CHEAPEST cell here, so the machine proposal is
        withdrawn entirely: human confirmation required, no fall-through
        to the next offer (the estimator must see the scale conflict)."""
        # per-kg position
        tender = StructuredTender(
            tender_id="tnd_test02",
            title="Test Unit Veto Scale",
            source_document_id="doc_onlv_002",
            hierarchy=_make_hierarchy(),
            positions=[_pos("01", "Betonstahl", "10.000", "kg", index="A")],
        )
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "0.80", unit="t", qty=None)], "qte_a")
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "0.95", unit="kg", qty=None)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        # the per-t cell stays visible with the incompatibility remark ...
        cell_a = next(c for c in row.cells if c.supplier_id == "sup_a")
        assert cell_a.unit_price == Decimal("0.80")
        assert cell_a.remark and "(incompatible)" in cell_a.remark
        # ... but as the cheapest cell it withdraws the machine proposal
        assert row.selected_supplier_id is None
        assert "D7" in (row.selection_rationale or "")
        assert "human confirmation" in (row.selection_rationale or "")

    def test_same_dimension_different_scale_clean_offer_still_selectable(self):
        """Counter-case: with the per-t offer absent, the per-kg offer on
        the per-kg position selects normally — the scale veto never blocks
        a genuinely compatible offer."""
        tender = StructuredTender(
            tender_id="tnd_test02",
            title="Test Unit Veto Scale Clean",
            source_document_id="doc_onlv_002",
            hierarchy=_make_hierarchy(),
            positions=[_pos("01", "Betonstahl", "10.000", "kg", index="A")],
        )
        q2 = _quote("sup_b", [_line("01.01.01.01.01A", "0.95", unit="kg", qty=None)], "qte_b")
        ps = build_preisspiegel(tender, [q2], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id == "sup_b"
        assert row.selection_rationale == "Cheapest grounded offer (machine proposal)"

    def test_same_physical_unit_alias_not_vetoed(self):
        """Counter-case: cbm on an m³ position and lfm on an m position are
        the SAME physical unit (factor equality) — selectable, remark only."""
        tender = StructuredTender(
            tender_id="tnd_test02",
            title="Test Unit Alias Volume",
            source_document_id="doc_onlv_002",
            hierarchy=_make_hierarchy(),
            positions=[_pos("01", "Erdaushub", "10.000", "m3", index="A")],
        )
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "12.00", unit="cbm", qty=None)], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test02")
        row = next(r for r in ps.rows if r.position_number == "01.01.01.01.01A")
        assert row.selected_supplier_id == "sup_a"


# ---------------------------------------------------------------------------
# PricedLV tests
# ---------------------------------------------------------------------------


class TestBuildPricedLV:
    def test_basic_build(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        plv, _unpriced = build_priced_lv(tender, ps, "doc_onlv_001")
        assert isinstance(plv, PricedLV)
        assert len(plv.positions) == 1
        assert plv.positions[0].unit_price == Decimal("80.00")

    def test_unpriced_positions_excluded(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        plv, unpriced = build_priced_lv(tender, ps, "doc_onlv_001")
        assert len(plv.positions) == 1
        assert "01.01.01.01.02B" in unpriced
        assert "01.01.01.01.03C" in unpriced

    def test_netto_sums(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.01A", "80.00")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        plv, _unpriced = build_priced_lv(tender, ps, "doc_onlv_001")
        assert plv.nettosumme == Decimal("8000.00")

    def test_eventualposition_excluded(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line("01.01.01.01.03C", "500.00", unit="t")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_test01")
        # Verify the eventualposition row has a selected supplier
        epos_row = next(r for r in ps.rows if r.position_number == "01.01.01.01.03C")
        assert epos_row.selected_supplier_id == "sup_a"
        # build_priced_lv should handle this: include the eventualposition
        plv, _unpriced = build_priced_lv(tender, ps, "doc_onlv_001")
        assert len(plv.positions) == 1
        assert plv.positions[0].item_type == ItemType.EVENTUALPOSITION
        # Eventualposition not counted in nettosumme
        assert plv.nettosumme == Decimal("0.00")
        # 10.000 t x 500.00 = 5000.00
        assert plv.eventual_summe == Decimal("5000.00")
