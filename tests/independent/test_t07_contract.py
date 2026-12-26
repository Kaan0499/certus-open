"""INDEPENDENT contract tests for the T07 compliance validation contract.

Written as the independence check. These tests are
derived from the FROZEN contracts ``spec/contracts/compliance.py`` and
``spec/contracts/priced.py`` -- NOT from any implementer's code.

T07's acceptance criteria (from tasks/dag.yaml):
  - Emits KO for: unpriced position, Kurztext > 60 chars, quantity scale
    breach, missing citation on a quoted price, arithmetic mismatch.
  - Emits WARNING for: price outliers, expired Bindefrist, unit mismatch
    against the LV.
  - ComplianceReport.rules_run lists every rule code evaluated.
  - Any KO makes export_blocked True and assert_exportable() raise.
  - A report with only WARNING/INFO passes.
  - No rule mutates the PricedLV.
"""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from pydantic import ValidationError

from spec.contracts.base import Citation
from spec.contracts.compliance import (
    ComplianceReport,
    RuleDomain,
    Severity,
    Violation,
)
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PreisspiegelRow,
    PriceComponents,
    PricedLV,
    PricedPosition,
    PriceOrigin,
    line_total,
)
from spec.contracts.tender import ItemType

CITATION = Citation(source_document_id="doc1", page=3, clause="LG 01/ULG 02")


def make_violation(
    severity: Severity = Severity.WARNING,
    code: str = "TEST_RULE",
    **overrides,
) -> Violation:
    data = {"code": code, "severity": severity, "domain": RuleDomain.OENORM, "message": "test"}
    data.update(overrides)
    return Violation(**data)


def make_priced_position(**overrides) -> PricedPosition:
    data = {
        "position_number": "01.01.01.01.01",
        "kurztext": "Aushub maschinell",
        "quantity": "250.000",
        "unit": "m3",
        "unit_price": "8.50",
        "source_quote_id": "qte1",
        "citation": CITATION,
    }
    data.update(overrides)
    return PricedPosition(**data)


def make_priced_lv(*positions: PricedPosition) -> PricedLV:
    return PricedLV(
        tender_id="tnd_test",
        source_document_id="doc1",
        positions=list(positions) if positions else [make_priced_position()],
    )


# --------------------------------------------------------------------------
# line_total function -- the single rounding rule
# --------------------------------------------------------------------------


def test_line_total_exact():
    assert line_total(Decimal("250.000"), Decimal("8.50")) == Decimal("2125.00")


def test_line_total_halves_up():
    # 1.005 * 1.000 = 1.005 -> rounds HALF_UP to 1.01
    assert line_total(Decimal("1.005"), Decimal("1.000")) == Decimal("1.01")


def test_line_total_halves_down():
    # 1.004 * 1.000 = 1.004 -> rounds to 1.00
    assert line_total(Decimal("1.004"), Decimal("1.000")) == Decimal("1.00")


def test_line_total_symmetric_half():
    # 0.5 * 0.01 = 0.005 -> HALF_UP -> 0.01
    assert line_total(Decimal("1.000"), Decimal("0.005")) == Decimal("0.01")


# --------------------------------------------------------------------------
# Violation: KO cannot be acknowledged
# --------------------------------------------------------------------------


def test_ko_violation_cannot_be_acknowledged():
    with pytest.raises(ValidationError, match="cannot be acknowledged"):
        Violation(
            code="KO_RULE",
            severity=Severity.KO,
            message="bad",
            acknowledged_by="someone",
        )


def test_warning_violation_can_be_acknowledged():
    v = Violation(
        code="WARN_RULE",
        severity=Severity.WARNING,
        message="fyi",
        acknowledged_by="reviewer@test.example.com",
    )
    assert v.acknowledged_by == "reviewer@test.example.com"


def test_info_violation_can_be_acknowledged():
    v = Violation(
        code="INFO_RULE",
        severity=Severity.INFO,
        message="fyi",
        acknowledged_by="reviewer@test.example.com",
    )
    assert v.acknowledged_by == "reviewer@test.example.com"


# --------------------------------------------------------------------------
# ComplianceReport: export_blocked
# --------------------------------------------------------------------------


def test_no_violations_not_blocked():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
    )
    assert r.export_blocked is False
    assert r.passed is True


def test_ko_blocks_export():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[make_violation(Severity.KO)],
    )
    assert r.export_blocked is True
    assert r.passed is False


def test_warnings_alone_do_not_block():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[
            make_violation(Severity.WARNING),
            make_violation(Severity.INFO),
        ],
    )
    assert r.export_blocked is False
    assert r.passed is True


# --------------------------------------------------------------------------
# ComplianceReport: assert_exportable
# --------------------------------------------------------------------------


def test_assert_exportable_passes_when_no_ko():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[make_violation(Severity.WARNING)],
    )
    r.assert_exportable()  # should not raise


def test_assert_exportable_raises_on_ko():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[make_violation(Severity.KO, code="MISSING_PRICE")],
    )
    with pytest.raises(ValueError, match="MISSING_PRICE"):
        r.assert_exportable()


def test_assert_exportable_lists_all_ko_codes():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[
            make_violation(Severity.KO, code="KO_A"),
            make_violation(Severity.KO, code="KO_B"),
        ],
    )
    with pytest.raises(ValueError, match="KO_A") as exc_info:
        r.assert_exportable()
    assert "KO_B" in str(exc_info.value)


# --------------------------------------------------------------------------
# ComplianceReport: summary and by_severity
# --------------------------------------------------------------------------


def test_summary_counts():
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[
            make_violation(Severity.KO),
            make_violation(Severity.WARNING),
            make_violation(Severity.WARNING),
            make_violation(Severity.INFO),
        ],
    )
    s = r.summary()
    assert s == {"KO": 1, "WARNING": 2, "INFO": 1}


def test_by_severity_filters():
    v_ko = make_violation(Severity.KO)
    v_w = make_violation(Severity.WARNING)
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[v_ko, v_w],
    )
    assert len(r.by_severity(Severity.KO)) == 1
    assert len(r.by_severity(Severity.WARNING)) == 1
    assert len(r.by_severity(Severity.INFO)) == 0


def test_unacknowledged_warnings():
    v1 = make_violation(Severity.WARNING, code="W1")
    v2 = make_violation(Severity.WARNING, code="W2", acknowledged_by="human@test.example.com")
    r = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[v1, v2],
    )
    assert len(r.unacknowledged_warnings) == 1
    assert r.unacknowledged_warnings[0].code == "W1"


# --------------------------------------------------------------------------
# ComplianceReport: unique violation_id enforced
# --------------------------------------------------------------------------


def test_duplicate_violation_id_rejected():
    v = make_violation(Severity.WARNING, code="DUP")
    with pytest.raises(ValidationError, match="violation_id"):
        ComplianceReport(
            tender_id="t1",
            subject_id="plv1",
            subject_type="PricedLV",
            violations=[v, v],
        )


# --------------------------------------------------------------------------
# PricedPosition provenance chain
# --------------------------------------------------------------------------


def test_supplier_quote_needs_quote_id_and_citation():
    with pytest.raises(ValidationError, match="source_quote_id"):
        PricedPosition(
            position_number="01.01.01.01.01",
            kurztext="test",
            quantity="1.000",
            unit="m3",
            unit_price="10.00",
            citation=CITATION,
        )
    with pytest.raises(ValidationError, match="citation"):
        PricedPosition(
            position_number="01.01.01.01.01",
            kurztext="test",
            quantity="1.000",
            unit="m3",
            unit_price="10.00",
            source_quote_id="qte1",
        )


def test_supplier_quote_valid_with_both():
    pp = PricedPosition(
        position_number="01.01.01.01.01",
        kurztext="test",
        quantity="1.000",
        unit="m3",
        unit_price="10.00",
        source_quote_id="qte1",
        citation=CITATION,
    )
    assert pp.origin is PriceOrigin.SUPPLIER_QUOTE


def test_historical_needs_reviewed_by():
    with pytest.raises(ValidationError, match="reviewed_by"):
        PricedPosition(
            position_number="01.01.01.01.01",
            kurztext="test",
            quantity="1.000",
            unit="m3",
            unit_price="10.00",
            origin=PriceOrigin.HISTORICAL,
        )
    pp = PricedPosition(
        position_number="01.01.01.01.01",
        kurztext="test",
        quantity="1.000",
        unit="m3",
        unit_price="10.00",
        origin=PriceOrigin.HISTORICAL,
        reviewed_by="estimator@gc.example.com",
    )
    assert pp.origin is PriceOrigin.HISTORICAL


def test_manual_needs_no_reviewed_by():
    pp = PricedPosition(
        position_number="01.01.01.01.01",
        kurztext="test",
        quantity="1.000",
        unit="m3",
        unit_price="10.00",
        origin=PriceOrigin.MANUAL,
    )
    assert pp.origin is PriceOrigin.MANUAL


def test_estimate_needs_reviewed_by():
    with pytest.raises(ValidationError, match="reviewed_by"):
        PricedPosition(
            position_number="01.01.01.01.01",
            kurztext="test",
            quantity="1.000",
            unit="m3",
            unit_price="10.00",
            origin=PriceOrigin.ESTIMATE,
        )
    pp = PricedPosition(
        position_number="01.01.01.01.01",
        kurztext="test",
        quantity="1.000",
        unit="m3",
        unit_price="10.00",
        origin=PriceOrigin.ESTIMATE,
        reviewed_by="human@test.example.com",
    )
    assert pp.origin is PriceOrigin.ESTIMATE


# --------------------------------------------------------------------------
# PriceComponents
# --------------------------------------------------------------------------


def test_price_components_negative_rejected():
    with pytest.raises(ValidationError):
        PriceComponents(lohnanteil=Decimal("-1.00"))


def test_price_components_sum_both_none():
    pc = PriceComponents()
    assert pc.sum() is None


def test_price_components_sum_one_none():
    pc = PriceComponents(lohnanteil=Decimal("10.00"))
    assert pc.sum() == Decimal("10.00")


def test_price_components_sum_both():
    pc = PriceComponents(lohnanteil=Decimal("10.00"), sonstiges=Decimal("5.00"))
    assert pc.sum() == Decimal("15.00")


def test_price_components_must_sum_to_unit_price():
    with pytest.raises(ValidationError, match="sum"):
        PricedPosition(
            position_number="01.01.01.01.01",
            kurztext="test",
            quantity="1.000",
            unit="m3",
            unit_price="10.00",
            source_quote_id="qte1",
            citation=CITATION,
            components=PriceComponents(lohnanteil=Decimal("6.00"), sonstiges=Decimal("3.00")),
        )


# --------------------------------------------------------------------------
# PricedPosition: total_price and counts_toward_total
# --------------------------------------------------------------------------


def test_total_price_uses_line_total():
    pp = make_priced_position(quantity="250.000", unit_price="8.50")
    assert pp.total_price == Decimal("2125.00")


def test_eventualposition_excluded_from_total():
    pp = make_priced_position(item_type=ItemType.EVENTUALPOSITION)
    assert pp.counts_toward_total is False


def test_grundposition_counts_toward_total():
    pp = make_priced_position()
    assert pp.counts_toward_total is True


# --------------------------------------------------------------------------
# PricedLV financial chain
# --------------------------------------------------------------------------


def test_nettosumme_basic():
    lv = make_priced_lv(
        make_priced_position(unit_price="8.50", quantity="250.000"),
        make_priced_position(
            position_number="01.01.01.01.02",
            unit_price="185.00",
            quantity="45.500",
        ),
    )
    expected = Decimal("2125.00") + Decimal("8417.50")
    assert lv.nettosumme == expected


def test_eventualposition_goes_to_eventual_summe():
    lv = make_priced_lv(
        make_priced_position(unit_price="8.50", quantity="250.000"),
        make_priced_position(
            position_number="01.01.01.01.02",
            unit_price="100.00",
            quantity="1.000",
            item_type=ItemType.EVENTUALPOSITION,
        ),
    )
    assert lv.nettosumme == Decimal("2125.00")
    assert lv.eventual_summe == Decimal("100.00")


def test_umsatzsteuer_20_percent():
    lv = make_priced_lv(make_priced_position(unit_price="1000.00", quantity="1.000"))
    assert lv.nettosumme == Decimal("1000.00")
    assert lv.umsatzsteuer == Decimal("200.00")
    assert lv.bruttosumme == Decimal("1200.00")


def test_nachlass_reduces_nettosumme_for_vat():
    lv = make_priced_lv(make_priced_position(unit_price="1000.00", quantity="1.000"))
    lv.nachlass_percent = Decimal("10.00")
    assert lv.nettosumme_nach_nachlass == Decimal("900.00")
    assert lv.umsatzsteuer == Decimal("180.00")
    assert lv.bruttosumme == Decimal("1080.00")


def test_nachlass_none_means_full_price():
    lv = make_priced_lv(make_priced_position(unit_price="1000.00", quantity="1.000"))
    assert lv.nachlass_percent is None
    assert lv.nettosumme_nach_nachlass == lv.nettosumme


def test_approved_at_without_approved_by_rejected():
    with pytest.raises(ValidationError, match="approved_by"):
        lv = make_priced_lv()
        lv.approved_at = datetime.now(UTC)


def test_approved_by_sets_is_approved():
    lv = make_priced_lv()
    assert lv.is_approved is False
    lv.approved_by = "estimator@gc.example.com"
    assert lv.is_approved is True


# --------------------------------------------------------------------------
# PricedLV unique positions
# --------------------------------------------------------------------------


def test_duplicate_position_numbers_rejected():
    with pytest.raises(ValidationError, match="duplicate"):
        make_priced_lv(
            make_priced_position(position_number="01.01.01.01.01"),
            make_priced_position(position_number="01.01.01.01.01"),
        )


# --------------------------------------------------------------------------
# Preisspiegel
# --------------------------------------------------------------------------


def test_preisspiegel_unique_rows():
    with pytest.raises(ValidationError, match="duplicate"):
        Preisspiegel(
            tender_id="t1",
            rows=[
                PreisspiegelRow(position_number="01.01.01.01.01", quantity="1.000", unit="m3"),
                PreisspiegelRow(position_number="01.01.01.01.01", quantity="2.000", unit="m3"),
            ],
        )


def test_preisspiegel_row_unique_suppliers():
    with pytest.raises(ValidationError, match="appears twice"):
        PreisspiegelRow(
            position_number="01.01.01.01.01",
            quantity="1.000",
            unit="m3",
            cells=[
                PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="10.00"),
                PreisspiegelCell(supplier_id="s1", quote_id="q2", unit_price="12.00"),
            ],
        )


def test_preisspiegel_coverage_empty():
    ps = Preisspiegel(tender_id="t1")
    assert ps.coverage == 0.0


def test_preisspiegel_coverage_calculation():
    ps = Preisspiegel(
        tender_id="t1",
        rows=[
            PreisspiegelRow(
                position_number="01.01.01.01.01",
                quantity="1.000",
                unit="m3",
                cells=[PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="10.00")],
                selected_supplier_id="s1",
            ),
            PreisspiegelRow(
                position_number="01.01.01.01.02",
                quantity="1.000",
                unit="m3",
            ),
        ],
    )
    assert ps.coverage == pytest.approx(0.5)
