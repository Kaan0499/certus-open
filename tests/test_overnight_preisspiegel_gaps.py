"""Overnight-testing Task 3: Preisspiegel gap-fill.

Covers domains/construction/reconcile/preisspiegel.py:
  - outlier flagging (>2x median, >=3 quotes)          lines ~101-109 (was uncovered)
  - select_price_for_position error + happy path       lines ~156-159 (was uncovered)
"""

from __future__ import annotations

from decimal import Decimal

import pytest

from domains.construction.reconcile.preisspiegel import (
    AUTO_SELECT_CONFIDENCE_THRESHOLD,
    build_preisspiegel,
    select_price_for_position,
)
from spec.contracts.base import Citation
from spec.contracts.priced import PreisspiegelRow
from spec.contracts.supplier import QuoteLine, QuoteStatus, SupplierQuote
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    Quantity,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Fixtures (mirror tests/test_t06_reconcile.py)
# ---------------------------------------------------------------------------


def _hierarchy() -> Hierarchy:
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


def _pos(nr: str = "01") -> Position:
    return Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal=nr,
        index="A",
        kurztext="Erdarbeiten",
        quantity=Quantity("100.000"),
        unit="m3",
        item_type=ItemType.GRUNDPOSITION,
    )


def _tender() -> StructuredTender:
    return StructuredTender(
        tender_id="tnd_ovn",
        title="Overnight",
        source_document_id="doc_onlv_001",
        hierarchy=_hierarchy(),
        positions=[_pos("01"), _pos("02"), _pos("03")],
    )


def _citation() -> Citation:
    return Citation(source_document_id="doc_reply_001", page=1, clause="pos.1.1")


def _line(pos: str, price: str, confidence: float = 0.95) -> QuoteLine:
    return QuoteLine(
        position_number=pos,
        unit_price=Decimal(price),
        quantity=Quantity("100.000"),
        unit="m3",
        confidence=confidence,
        citation=_citation(),
    )


def _quote(supplier_id: str, lines: list[QuoteLine], quote_id: str) -> SupplierQuote:
    return SupplierQuote(
        quote_id=quote_id,
        request_id="req_001",
        token="x" * 32,
        tender_id="tnd_ovn",
        package_id="pkg_001",
        supplier_id=supplier_id,
        status=QuoteStatus.PARSED,
        source_document_id="doc_reply_001",
        lines=lines,
    )


POS = "01.01.01.01.01A"


class TestOutlierFlagging:
    def test_price_above_double_median_flagged(self):
        """>=3 quotes; a price >2x the median is flagged is_outlier=True."""
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "12.00")], "qte_b")
        q3 = _quote("sup_c", [_line(POS, "50.00")], "qte_c")
        ps = build_preisspiegel(tender, [q1, q2, q3], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        cells = {c.supplier_id: c for c in row.cells}
        assert cells["sup_c"].is_outlier is True
        assert "outlier" in (cells["sup_c"].remark or "")
        assert cells["sup_a"].is_outlier is False
        assert cells["sup_b"].is_outlier is False
        # the outlier stays visible - never dropped
        assert len(row.cells) == 3

    def test_two_quotes_never_flagged_outlier(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "99.00")], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        assert all(c.is_outlier is False for c in row.cells)

    def test_cheapest_not_outlier_selected(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "12.00")], "qte_b")
        q3 = _quote("sup_c", [_line(POS, "50.00")], "qte_c")
        ps = build_preisspiegel(tender, [q1, q2, q3], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        assert row.selected_supplier_id == "sup_a"
        assert row.selection_rationale == "Cheapest grounded offer (machine proposal)"

    def test_outlier_remark_kept_original_remark(self):
        tender = _tender()
        outlier = _line(POS, "50.00")
        outlier.remark = "Mengenrabatt angefragt"
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "12.00")], "qte_b")
        q3 = _quote("sup_c", [outlier], "qte_c")
        ps = build_preisspiegel(tender, [q1, q2, q3], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        cell = next(c for c in row.cells if c.supplier_id == "sup_c")
        assert "Mengenrabatt angefragt" in cell.remark
        assert "outlier" in cell.remark


class TestSelectPriceForPosition:
    def test_unknown_supplier_raises(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        ps = build_preisspiegel(tender, [q1], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        with pytest.raises(ValueError):
            select_price_for_position(row, "sup_not_there", "human override")

    def test_known_supplier_updates_selection(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "10.00")], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "12.00")], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        updated = select_price_for_position(row, "sup_b", "human override")
        assert isinstance(updated, PreisspiegelRow)
        assert updated.selected_supplier_id == "sup_b"
        assert updated.selection_rationale == "human override"
        # the original row is untouched (pure function)
        assert row.selected_supplier_id == "sup_a"


class TestAutoSelectThreshold:
    def test_below_threshold_never_auto_selected(self):
        tender = _tender()
        q1 = _quote("sup_a", [_line(POS, "8.00", confidence=0.6)], "qte_a")
        q2 = _quote("sup_b", [_line(POS, "12.00", confidence=0.95)], "qte_b")
        ps = build_preisspiegel(tender, [q1, q2], "tnd_ovn")
        row = next(r for r in ps.rows if r.position_number == POS)
        # cheapest (8.00) is below the gate -> nothing auto-selected
        assert row.selected_supplier_id is None
        assert row.selection_rationale and "human confirmation" in row.selection_rationale
        assert AUTO_SELECT_CONFIDENCE_THRESHOLD == 0.75
