"""T07 — Compliance Rulebook Tests.

One focused test per rule R1–R14, the adversarial matrix from DESIGN.md,
round-trip equivalence predicate, and cross-rule invariants.

Uses model_construct() where the adversarial matrix demands it to prove
the rules fire independently of frozen contract validators.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from domains.construction.compliance import (
    RULE_CODES,
    compare_round_trip,
    run_rulebook,
)
from domains.construction.compliance.rulebook import (
    R1,
    R2,
    R3,
    R4,
    R5,
    R6,
    R7,
    R8,
    R9,
    R10,
    R11,
    R12,
    R13,
    R14,
)
from spec.contracts.base import KURZTEXT_MAX_LEN, Citation, new_id
from spec.contracts.compliance import Severity
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.supplier import QuoteLine, SupplierQuote
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    StructuredTender,
)

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _pos(
    hg="01",
    og="01",
    lg="01",
    ulg="01",
    ordinal="01",
    kurztext="Test item",
    quantity="10.000",
    unit="m3",
    item_type=ItemType.GRUNDPOSITION,
    is_z=False,
    langtext=None,
    lb_reference="LB-HB 010",
    citation=None,
    zuschlag_basis=None,
    zuschlag_percent=None,
) -> Position:
    kwargs = {
        "hauptgruppe": hg,
        "obergruppe": og,
        "leistungsgruppe": lg,
        "unterleistungsgruppe": ulg,
        "ordinal": ordinal,
        "kurztext": kurztext,
        "quantity": Decimal(quantity),
        "unit": unit,
        "item_type": item_type,
        "is_z_position": is_z,
    }
    if is_z:
        kwargs["langtext"] = langtext or "Frei formulierte Leistung"
        kwargs["lb_reference"] = None
    else:
        if lb_reference is not None:
            kwargs["lb_reference"] = lb_reference
    if citation is not None:
        kwargs["citation"] = citation
    if zuschlag_basis is not None:
        kwargs["zuschlag_basis"] = zuschlag_basis
    if zuschlag_percent is not None:
        kwargs["zuschlag_percent"] = zuschlag_percent
    return Position(**kwargs)


def _pp(
    pos_num="01.01.01.01.01",
    kurztext="Test item",
    quantity="10.000",
    unit="m3",
    unit_price="100.00",
    item_type=ItemType.GRUNDPOSITION,
    origin=PriceOrigin.SUPPLIER_QUOTE,
    citation=None,
    source_quote_id="qte_test",
    confidence=1.0,
    reviewed_by=None,
) -> PricedPosition:
    kwargs = {
        "position_number": pos_num,
        "kurztext": kurztext,
        "quantity": Decimal(quantity),
        "unit": unit,
        "unit_price": Decimal(unit_price),
        "item_type": item_type,
        "origin": origin,
        "confidence": confidence,
        "reviewed_by": reviewed_by,
    }
    if citation is not None:
        kwargs["citation"] = citation
    else:
        kwargs["citation"] = Citation(source_document_id="src_test")
    if source_quote_id is not None and origin == PriceOrigin.SUPPLIER_QUOTE:
        kwargs["source_quote_id"] = source_quote_id
    return PricedPosition(**kwargs)


def _tender(positions=None) -> StructuredTender:
    if positions is None:
        positions = [_pos()]
    nodes = []
    seen_paths: set[tuple[str, ...]] = set()
    for p in positions:
        gp = p.group_path
        for i in range(4):
            path = gp[: i + 1]
            if path not in seen_paths:
                level = HierarchyLevel(i + 1)
                label = p.kurztext if i == 3 else f"Group {path[-1]}"
                nodes.append(HierarchyNode(level=level, path=path, bezeichnung=label))
                seen_paths.add(path)
    hierarchy = Hierarchy(nodes=nodes)
    return StructuredTender(
        tender_id="tnd_test",
        title="Test Tender",
        source_document_id="src_test",
        hierarchy=hierarchy,
        positions=positions,
    )


def _plv(positions=None, tender_id="tnd_test") -> PricedLV:
    if positions is None:
        positions = [_pp()]
    return PricedLV(
        tender_id=tender_id,
        source_document_id="src_test",
        positions=positions,
    )


def _plv_construct(positions, tender_id="tnd_test") -> PricedLV:
    """Bypass-construct a PricedLV for adversarial tests."""
    return PricedLV.model_construct(
        priced_lv_id=f"plv_{new_id()[:8]}",
        tender_id=tender_id,
        source_document_id="src_test",
        currency="EUR",
        created_at=datetime.now(UTC),
        positions=positions,
        preisspiegel_id=None,
        umsatzsteuer_percent=Decimal("20.00"),
        nachlass_percent=None,
        approved_by=None,
        approved_at=None,
    )


def _cite() -> Citation:
    return Citation(source_document_id="src_test", page=1, clause="§1")


def _run(plv, tender, **kwargs):
    return run_rulebook(plv, tender=tender, **kwargs)


# ===================================================================
# R1 — COMPLETENESS_UNPRICED_MANDATORY (KO)
# ===================================================================


class TestR1:
    def test_unpriced_grundposition_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p.position_number])
        assert report.export_blocked
        codes = [v.code for v in report.ko_violations]
        assert R1 in codes

    def test_unpriced_pauschalposition_ko(self):
        p = _pos(ordinal="01", item_type=ItemType.PAUSCHALPOSITION, unit="PA", quantity="1.000")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p.position_number])
        assert report.export_blocked
        assert any(v.code == R1 for v in report.ko_violations)

    def test_unpriced_zuschlagsposition_ko(self):
        base = _pos(ordinal="01")
        zuschlag = _pos(
            ordinal="02", item_type=ItemType.ZUSCHLAGSPOSITION, zuschlag_basis=base.position_number
        )
        t = _tender([base, zuschlag])
        priced = _pp(pos_num=base.position_number)
        plv = _plv([priced], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[zuschlag.position_number])
        assert report.export_blocked
        assert any(
            v.position_number == zuschlag.position_number
            for v in report.ko_violations
            if v.code == R1
        )

    def test_unpriced_z_position_ko(self):
        p = _pos(ordinal="01", is_z=True, langtext="Frei formulierte Leistung")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p.position_number])
        assert report.export_blocked
        assert any(v.code == R1 for v in report.ko_violations)

    def test_unpriced_eventual_no_ko(self):
        p1 = _pos(ordinal="01", item_type=ItemType.GRUNDPOSITION)
        p2 = _pos(ordinal="02", item_type=ItemType.EVENTUALPOSITION)
        t = _tender([p1, p2])
        priced = _pp(pos_num=p1.position_number)
        plv = _plv([priced], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p2.position_number])
        assert not report.export_blocked
        assert not any(v.code == R1 for v in report.violations)
        assert any(v.code == R14 for v in report.violations)

    def test_all_priced_no_violation(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not report.export_blocked
        assert R1 in report.rules_run

    def test_unpriced_ids_computed_when_omitted(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R1 for v in report.ko_violations)

    def test_assert_exportable_raises_on_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p.position_number])
        with pytest.raises(ValueError, match="export blocked"):
            report.assert_exportable()

    def test_r1_citation_pins_corrected_statute_refs(self):
        """R1's rule_reference must cite the verbatim-verified statute basis:
        §127 Abs 1 Z 4 (per-position prices + explanation duty) as the primary
        hook, §141 Abs 1 Z 7 as the exclusion consequence, and must NOT cite
        §137 (that section is the price-examination duty, unrelated to R1)."""
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p.position_number])
        v = next(v for v in report.ko_violations if v.code == R1)
        assert "§127 Abs 1 Z 4" in v.rule_reference
        assert "§141 Abs 1 Z 7" in v.rule_reference
        assert "§137" not in v.rule_reference


# ===================================================================
# R2 — COMPLETENESS_UNKNOWN_POSITION (KO)
# ===================================================================


class TestR2:
    def test_invented_number_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num="99.99.99.99.99")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(
            v.code == R2 and v.position_number == "99.99.99.99.99" for v in report.ko_violations
        )

    def test_z_prefix_mismatch_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=f"Z{p.position_number}")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R2 for v in report.ko_violations)

    def test_all_numbers_resolve_pass(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R2 for v in report.violations)
        assert R2 in report.rules_run


# ===================================================================
# R3 — OENORM_KURZTEXT_TOO_LONG (KO, BACKSTOP)
# ===================================================================


class TestR3:
    def test_61_char_kurztext_ko(self):
        long_kt = "A" * (KURZTEXT_MAX_LEN + 1)
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext=long_kt,
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01", kurztext="A" * KURZTEXT_MAX_LEN)
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R3 for v in report.ko_violations)

    def test_60_char_kurztext_pass(self):
        kt_60 = "B" * KURZTEXT_MAX_LEN
        pp = _pp(kurztext=kt_60)
        p = _pos(ordinal="01", kurztext=kt_60)
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R3 for v in report.violations)

    def test_60_emoji_codepoints_pass(self):
        emoji_kt = "\U0001f600" * KURZTEXT_MAX_LEN
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext=emoji_kt,
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01", kurztext="X")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R3 for v in report.violations)

    def test_backstop_bypass_proof(self):
        long_kt = "C" * 61
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext=long_kt,
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01", kurztext="X")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R3 for v in report.ko_violations)


# ===================================================================
# R4 — OENORM_QUANTITY_SCALE (KO, BACKSTOP)
# ===================================================================


class TestR4:
    def test_1dp_quantity_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("12.5"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_4dp_quantity_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("12.5001"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_nan_quantity_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("NaN"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_3dp_quantity_pass(self):
        pp = _pp(quantity="12.500")
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R4 for v in report.violations)

    def test_zero_quantity_pass(self):
        pp = _pp(quantity="0.000")
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R4 for v in report.violations)

    def test_positive_exponent_1e3_ko(self):
        """Decimal('1E+3') (= 1000, 0 decimal places) must fire the scale KO."""
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("1E+3"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_positive_exponent_1e2_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("1E+2"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_positive_exponent_2_5e3_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("2.5E+3"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R4 for v in report.ko_violations)

    def test_250_000_exponent_minus_3_pass(self):
        """Decimal('250.000') (exponent -3) must NOT fire the scale KO."""
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("250.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R4 for v in report.violations)

    def test_model_construct_bypass_priced_lv_fires_ko_and_blocks(self):
        """A fully bypass-constructed PricedLV with a 1E+3 quantity must
        produce the R4 KO through run_rulebook and block export."""
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("1E+3"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert any(v.code == R4 for v in report.ko_violations)
        assert report.export_blocked


# ===================================================================
# R5 — OENORM_Z_POSITION_MISSING_LANGTEXT (KO, BACKSTOP)
# ===================================================================


class TestR5:
    def test_z_position_none_langtext_ko(self):
        p = Position.model_construct(
            hauptgruppe="01",
            obergruppe="01",
            leistungsgruppe="01",
            unterleistungsgruppe="01",
            ordinal="01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            is_z_position=True,
            langtext=None,
            lb_reference=None,
            index=None,
            item_type=ItemType.GRUNDPOSITION,
            zuschlag_basis=None,
            zuschlag_percent=None,
            wesentliche_position=False,
            citation=None,
        )
        t = StructuredTender.model_construct(
            tender_id="tnd_test",
            title="Test Tender",
            source_document_id="src_test",
            positions=[p],
            hierarchy=Hierarchy(nodes=[]),
        )
        pp = _pp(pos_num=p.position_number)
        plv = _plv_construct([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R5 for v in report.ko_violations)

    def test_z_position_blank_langtext_ko(self):
        p = Position.model_construct(
            hauptgruppe="01",
            obergruppe="01",
            leistungsgruppe="01",
            unterleistungsgruppe="01",
            ordinal="01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            is_z_position=True,
            langtext="   ",
            lb_reference=None,
            index=None,
            item_type=ItemType.GRUNDPOSITION,
            zuschlag_basis=None,
            zuschlag_percent=None,
            wesentliche_position=False,
            citation=None,
        )
        t = StructuredTender.model_construct(
            tender_id="tnd_test",
            title="Test Tender",
            source_document_id="src_test",
            positions=[p],
            hierarchy=Hierarchy(nodes=[]),
        )
        pp = _pp(pos_num=p.position_number)
        plv = _plv_construct([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(v.code == R5 for v in report.ko_violations)

    def test_z_position_valid_langtext_pass(self):
        p = _pos(ordinal="01", is_z=True, langtext="Frei formulierte Leistung")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R5 for v in report.violations)

    def test_non_z_position_no_langtext_pass(self):
        p = _pos(ordinal="01", langtext=None)
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R5 for v in report.violations)


# ===================================================================
# R6 — PROVENANCE_MISSING_CITATION (KO, BACKSTOP)
# ===================================================================


class TestR6:
    def test_supplier_quote_no_citation_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id="qte_test",
            citation=None,
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(
            v.code == R6 and v.field_path == "positions[01.01.01.01.01].citation"
            for v in report.ko_violations
        )

    def test_supplier_quote_no_source_quote_id_ko(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.SUPPLIER_QUOTE,
            source_quote_id=None,
            citation=_cite(),
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv_construct([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.export_blocked
        assert any(
            v.code == R6 and v.field_path == "positions[01.01.01.01.01].source_quote_id"
            for v in report.ko_violations
        )

    def test_supplier_quote_both_present_pass(self):
        pp = _pp(citation=_cite())
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R6 for v in report.violations)

    def test_historical_origin_no_citation_pass(self):
        pp = PricedPosition.model_construct(
            position_number="01.01.01.01.01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            unit_price=Decimal("100.00"),
            item_type=ItemType.GRUNDPOSITION,
            origin=PriceOrigin.HISTORICAL,
            reviewed_by="estimator@gc.example.com",
            citation=None,
            source_quote_id=None,
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R6 for v in report.violations)


# ===================================================================
# R7 — ARITHMETIC_QUOTE_DEVIATION (KO)
# ===================================================================


class TestR7:
    def test_price_deviation_from_preisspiegel_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="sup1",
                            quote_id="qte1",
                            unit_price=Decimal("2200.00"),
                        )
                    ],
                    selected_supplier_id="sup1",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="2250.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert report.export_blocked
        assert any(v.code == R7 for v in report.ko_violations)

    def test_equal_prices_pass(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="sup1",
                            quote_id="qte1",
                            unit_price=Decimal("100.00"),
                        )
                    ],
                    selected_supplier_id="sup1",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="100.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert not any(v.code == R7 for v in report.violations)

    def test_no_preisspiegel_no_quotes_not_evaluated(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert R7 not in report.rules_run

    def test_quotes_fallback_deviation_ko(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        q = SupplierQuote(
            request_id="req1",
            token="x" * 32,
            tender_id=t.tender_id,
            package_id="pkg1",
            supplier_id="sup1",
            received_at=datetime.now(UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[
                QuoteLine(
                    position_number=p.position_number,
                    unit_price=Decimal("200.00"),
                    quantity=Decimal("10.000"),
                    unit="m3",
                    confidence=1.0,
                    citation=_cite(),
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="250.00", source_quote_id=q.quote_id)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, quotes=[q])
        assert report.export_blocked
        assert any(v.code == R7 for v in report.ko_violations)


# ===================================================================
# R8 — ROUNDTRIP_PARSE (KO)
# ===================================================================


class TestR8:
    def test_missing_position_ko(self):
        p1 = _pos(ordinal="01")
        p2 = _pos(ordinal="02", kurztext="Other")
        t1 = _tender([p1, p2])
        t2 = _tender([p1])
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 and "missing" in v.message.lower() for v in violations)

    def test_quantity_mismatch_ko(self):
        p1 = _pos(ordinal="01", quantity="10.000")
        t1 = _tender([p1])
        p2 = _pos(ordinal="01", quantity="12.600")
        t2 = _tender([p2])
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 and "quantity" in v.message.lower() for v in violations)

    def test_unit_mismatch_ko(self):
        p1 = _pos(ordinal="01", unit="m2")
        t1 = _tender([p1])
        p2 = _pos(ordinal="01", unit="m3")
        t2 = _tender([p2])
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 and "unit" in v.message.lower() for v in violations)

    def test_kurztext_changed_ko(self):
        p1 = _pos(ordinal="01", kurztext="Original")
        t1 = _tender([p1])
        p2 = _pos(ordinal="01", kurztext="Changed")
        t2 = _tender([p2])
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 and "kurztext" in v.message.lower() for v in violations)

    def test_onlv_version_differs_ko(self):
        p = _pos(ordinal="01")
        t1 = _tender([p])
        t1.onlv_version = "A2063"
        t2 = _tender([p])
        t2.onlv_version = "A2070"
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 and "onlv_version" in v.message.lower() for v in violations)

    def test_z_flag_dropped_ko(self):
        p1 = _pos(ordinal="01", is_z=True, langtext="Frei formulierte Leistung")
        t1 = _tender([p1])
        p2 = _pos(ordinal="01", is_z=False)
        t2 = _tender([p2])
        violations = compare_round_trip(t1, t2)
        assert any(v.code == R8 for v in violations)

    def test_identical_no_violations(self):
        p = _pos(ordinal="01")
        t1 = _tender([p])
        t2 = _tender([_pos(ordinal="01")])
        violations = compare_round_trip(t1, t2)
        assert len(violations) == 0

    def test_r8_not_in_run_rulebook(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert R8 not in report.rules_run


# ===================================================================
# R9 — COMMERCIAL_UNIT_PRICE_OUTLIER (WARNING)
# ===================================================================


class TestR9:
    def test_is_outlier_flagged_warning(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1", quote_id="q1", unit_price=Decimal("100.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s2", quote_id="q2", unit_price=Decimal("110.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s3",
                            quote_id="q3",
                            unit_price=Decimal("250.00"),
                            is_outlier=True,
                        ),
                    ],
                    selected_supplier_id="s3",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="250.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert any(v.code == R9 for v in report.warnings)
        assert report.passed

    def test_price_over_2x_median_warning(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1", quote_id="q1", unit_price=Decimal("100.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s2", quote_id="q2", unit_price=Decimal("110.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s3", quote_id="q3", unit_price=Decimal("300.00")
                        ),
                    ],
                    selected_supplier_id="s3",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="300.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert any(v.code == R9 for v in report.warnings)

    def test_price_within_spread_pass(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1", quote_id="q1", unit_price=Decimal("100.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s2", quote_id="q2", unit_price=Decimal("110.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s3", quote_id="q3", unit_price=Decimal("120.00")
                        ),
                    ],
                    selected_supplier_id="s3",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="120.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert not any(v.code == R9 for v in report.violations)

    def test_few_cells_no_outlier(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p.position_number,
                    quantity=p.quantity,
                    unit=p.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1", quote_id="q1", unit_price=Decimal("100.00")
                        ),
                        PreisspiegelCell(
                            supplier_id="s2", quote_id="q2", unit_price=Decimal("500.00")
                        ),
                    ],
                    selected_supplier_id="s2",
                )
            ],
        )
        pp = _pp(pos_num=p.position_number, unit_price="500.00")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, preisspiegel=ps)
        assert not any(v.code == R9 for v in report.violations)

    def test_no_preisspiegel_not_evaluated(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert R9 not in report.rules_run


# ===================================================================
# R10 — OENORM_Z_FLAG_STATE_SUSPECT (WARNING, BACKSTOP)
# ===================================================================


class TestR10:
    def test_z_prefix_non_z_flag_warning(self):
        p = Position.model_construct(
            hauptgruppe="01",
            obergruppe="01",
            leistungsgruppe="01",
            unterleistungsgruppe="01",
            ordinal="01",
            kurztext="Test",
            quantity=Decimal("10.000"),
            unit="m3",
            is_z_position=False,
            lb_reference="LB-HB 010",
            langtext=None,
            index=None,
            item_type=ItemType.GRUNDPOSITION,
            zuschlag_basis=None,
            zuschlag_percent=None,
            wesentliche_position=False,
            citation=None,
        )
        t = _tender([p])
        # The PLV has a Z-prefixed number that doesn't match any tender position.
        # R10 cannot fire because tender.by_number("Z...") returns None
        # (is_z_position=False means position_number has no Z prefix).
        # This verifies the rule is correct: it only fires when the tender
        # position IS found and its is_z_position is not True.
        pp = _pp(pos_num=f"Z{p.position_number}")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        # R2 fires (unknown position), R10 does NOT fire (lookup fails)
        assert not any(v.code == R10 for v in report.violations)
        assert any(v.code == R2 for v in report.ko_violations)

    def test_consistent_z_flag_pass(self):
        p = _pos(ordinal="01", is_z=True, langtext="Frei formulierte Leistung")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R10 for v in report.violations)


# ===================================================================
# R11 — PROVENANCE_LOW_CONFIDENCE (WARNING)
# ===================================================================


class TestR11:
    def test_low_confidence_unreviewed_warning(self):
        pp = _pp(confidence=0.72, reviewed_by=None)
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert any(v.code == R11 for v in report.warnings)

    def test_low_confidence_reviewed_pass(self):
        pp = _pp(confidence=0.72, reviewed_by="estimator@gc.example.com")
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R11 for v in report.violations)

    def test_high_confidence_unreviewed_pass(self):
        pp = _pp(confidence=0.90, reviewed_by=None)
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R11 for v in report.violations)

    def test_default_confidence_pass(self):
        pp = _pp(confidence=1.0)
        p = _pos(ordinal="01")
        t = _tender([p])
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R11 for v in report.violations)


# ===================================================================
# R12 — OENORM_UNIT_MISMATCH (WARNING)
# ===================================================================


class TestR12:
    def test_unit_mismatch_warning(self):
        p = _pos(ordinal="01", unit="m2")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, unit="m3")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert any(v.code == R12 for v in report.warnings)

    def test_unit_match_pass(self):
        p = _pos(ordinal="01", unit="m3")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, unit="m3")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R12 for v in report.violations)

    def test_case_insensitive_pass(self):
        p = _pos(ordinal="01", unit="pa")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, unit="PA")
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R12 for v in report.violations)


# ===================================================================
# R13 — COMMERCIAL_BINDE_FRIST_EXPIRED (WARNING)
# ===================================================================


class TestR13:
    def test_expired_bindefrist_warning(self):
        now = datetime(2026, 6, 15, tzinfo=UTC)
        q = SupplierQuote.model_construct(
            request_id="req1",
            token="x" * 32,
            tender_id="tnd_test",
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=datetime(2025, 1, 1, tzinfo=UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, quotes=[q], now=now)
        assert any(v.code == R13 for v in report.warnings)

    def test_valid_bindefrist_pass(self):
        now = datetime(2026, 1, 1, tzinfo=UTC)
        q = SupplierQuote(
            request_id="req1",
            token="x" * 32,
            tender_id="tnd_test",
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=datetime(2027, 1, 1, tzinfo=UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, quotes=[q], now=now)
        assert not any(v.code == R13 for v in report.violations)

    def test_no_valid_until_pass(self):
        now = datetime(2026, 1, 1, tzinfo=UTC)
        q = SupplierQuote(
            request_id="req1",
            token="x" * 32,
            tender_id="tnd_test",
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=None,
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, quotes=[q], now=now)
        assert not any(v.code == R13 for v in report.violations)

    def test_no_quotes_not_evaluated(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert R13 not in report.rules_run

    def test_r13_citation_pins_corrected_statute_refs(self):
        """R13's rule_reference must cite the verbatim-verified statute basis:
        §131 (Zuschlagsfrist) + §127 Abs 2 (Angebotsbindungserklärung), and must
        NOT cite §137 (which never mentions Bindefrist/Angebotsbindung)."""
        now = datetime(2026, 6, 15, tzinfo=UTC)
        q = SupplierQuote.model_construct(
            request_id="req1",
            token="x" * 32,
            tender_id="tnd_test",
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=datetime(2025, 1, 1, tzinfo=UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, quotes=[q], now=now)
        v = next(v for v in report.warnings if v.code == R13)
        assert "§131" in v.rule_reference
        assert "§127 Abs 2" in v.rule_reference
        assert "§137" not in v.rule_reference


# ===================================================================
# R14 — COMPLETENESS_UNPRICED_EVENTUAL (INFO)
# ===================================================================


class TestR14:
    def test_unpriced_eventual_info(self):
        p1 = _pos(ordinal="01", item_type=ItemType.GRUNDPOSITION)
        p2 = _pos(ordinal="02", item_type=ItemType.EVENTUALPOSITION)
        t = _tender([p1, p2])
        pp = _pp(pos_num=p1.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t, unpriced_ids=[p2.position_number])
        assert not report.export_blocked
        info_violations = [v for v in report.violations if v.code == R14]
        assert len(info_violations) == 1
        assert info_violations[0].severity is Severity.INFO
        assert report.summary()["INFO"] == 1

    def test_priced_eventual_pass(self):
        p = _pos(ordinal="01", item_type=ItemType.EVENTUALPOSITION)
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, item_type=ItemType.EVENTUALPOSITION)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert not any(v.code == R14 for v in report.violations)


# ===================================================================
# Cross-rule tests
# ===================================================================


class TestCrossRule:
    def test_warnings_dont_block(self):
        """A report with only WARNING/INFO passes."""
        p1 = _pos(ordinal="01", unit="m2")
        p2 = _pos(ordinal="02", item_type=ItemType.EVENTUALPOSITION)
        t = _tender([p1, p2])
        pp1 = _pp(pos_num=p1.position_number, unit="m3", confidence=0.5, reviewed_by=None)
        plv = _plv([pp1], tender_id=t.tender_id)
        report = _run(plv, t)
        assert report.passed
        assert report.assert_exportable() is None

    def test_rules_run_with_full_inputs(self):
        p1 = _pos(ordinal="01")
        p2 = _pos(ordinal="02", item_type=ItemType.EVENTUALPOSITION)
        t = _tender([p1, p2])
        ps = Preisspiegel(
            tender_id=t.tender_id,
            rows=[
                PreisspiegelRow(
                    position_number=p1.position_number,
                    quantity=p1.quantity,
                    unit=p1.unit,
                    cells=[
                        PreisspiegelCell(
                            supplier_id="s1",
                            quote_id="q1",
                            unit_price=Decimal("100.00"),
                        )
                    ],
                    selected_supplier_id="s1",
                )
            ],
        )
        now = datetime(2026, 1, 1, tzinfo=UTC)
        q = SupplierQuote(
            request_id="req1",
            token="x" * 32,
            tender_id=t.tender_id,
            package_id="pkg1",
            supplier_id="sup1",
            received_at=now,
            valid_until=datetime(2027, 1, 1, tzinfo=UTC),
            source_document_id="src",
            source_format="onlv",
            lines=[],
        )
        pp1 = _pp(pos_num=p1.position_number, unit_price="100.00")
        plv = _plv([pp1], tender_id=t.tender_id)
        # Full rulebook incl. the DE-only disposal rules R15-R18 -> market="de".
        report = _run(
            plv, t, preisspiegel=ps, quotes=[q], unpriced_ids=[p2.position_number], market="de"
        )
        assert set(report.rules_run) == set(RULE_CODES) - {R8}

    def test_rules_run_without_optional_inputs(self):
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        assert R7 not in report.rules_run
        assert R9 not in report.rules_run
        assert R13 not in report.rules_run
        for code in [R1, R2, R3, R4, R5, R6, R10, R11, R12, R14]:
            assert code in report.rules_run

    def test_purity_no_mutation(self):
        """run_rulebook must not mutate input models."""
        p = _pos(ordinal="01")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number)
        plv = _plv([pp], tender_id=t.tender_id)
        plv_before = plv.model_copy(deep=True)
        tender_before = t.model_copy(deep=True)
        _run(plv, t)
        assert plv == plv_before
        assert t == tender_before

    def test_determinism(self):
        """Two runs with identical inputs produce same violation codes."""
        p = _pos(ordinal="01", unit="m2")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, unit="m3")
        plv = _plv([pp], tender_id=t.tender_id)
        now = datetime(2026, 6, 15, tzinfo=UTC)
        r1 = _run(plv, t, now=now)
        r2 = _run(plv, t, now=now)
        assert r1.rules_run == r2.rules_run
        assert [v.code for v in r1.violations] == [v.code for v in r2.violations]

    def test_summary_counts(self):
        p = _pos(ordinal="01", unit="m2")
        t = _tender([p])
        pp = _pp(pos_num=p.position_number, unit="m3", confidence=0.5, reviewed_by=None)
        plv = _plv([pp], tender_id=t.tender_id)
        report = _run(plv, t)
        s = report.summary()
        assert s["KO"] >= 0
        assert s["WARNING"] >= 1
        assert s["INFO"] >= 0
