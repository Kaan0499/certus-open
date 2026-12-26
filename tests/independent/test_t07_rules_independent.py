"""INDEPENDENT tests for the T07 rule catalog (rules.md), rules R1-R14.

Written as the independence check for T07.

SOURCE OF TRUTH: ``domains/construction/compliance/rules.md`` (frozen per-rule
spec) and ``domains/construction/compliance/DESIGN.md`` (architecture, §6
round-trip predicate). Severities are frozen: KO blocks export and cannot be
acknowledged; WARNING needs human acknowledgement; INFO informational.

INDEPENDENCE RULE: these tests import ONLY from ``spec.contracts.*``. the implementation's
implementation (``domains.construction.compliance.rulebook``) is deliberately
NOT imported. The rulebook lives in the domain implementation, so each rule's
contract surface is locked here instead:

- the rule metadata (code, severity, domain, rule_reference) per rules.md §1-§15,
- the trigger predicate each rule specifies (computed from the frozen models),
- the report-level gating that derives from the contract
  (``ComplianceReport.export_blocked`` / ``passed`` / ``assert_exportable``),
- the KO-cannot-be-acknowledged / WARNING-can rules encoded in ``Violation``,
- the R8 round-trip predicate via a reference oracle implemented from
  DESIGN.md §6 (independently of any implementer code).

Adversarial backstop rules (R3-R6, R10) fire on inputs the frozen contract
already rejects at construction; those tests build the malformed object with
``model_construct`` (the bypass path) exactly as rules.md §4-§7 describe.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from spec.contracts.base import KURZTEXT_MAX_LEN, Citation
from spec.contracts.compliance import (
    ComplianceReport,
    RuleDomain,
    Severity,
    Violation,
)
from spec.contracts.extraction import REVIEW_CONFIDENCE_THRESHOLD
from spec.contracts.priced import (
    PreisspiegelCell,
    PreisspiegelRow,
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.supplier import QuoteLine, QuoteStatus, SupplierQuote
from spec.contracts.tender import ItemType, Position, StructuredTender

CITATION = Citation(source_document_id="doc1", page=1)

# ---------------------------------------------------------------------------
# Frozen rule inventory (rules.md §1 + per-rule §2-§15, verbatim rule_reference)
# ---------------------------------------------------------------------------

RULE_SPEC: dict[str, dict] = {
    "R1": {
        "code": "COMPLETENESS_UNPRICED_MANDATORY",
        "severity": Severity.KO,
        "domain": RuleDomain.COMPLETENESS,
        "rule_reference": "OENORM A 2063 (Angebot: jede Position erhält einen "
        "Einheitspreis); BVergG 2018 §127 Abs 1 Z 4 (Inhalt der Angebote: Preise je "
        "Position; Erläuterungspflicht bei fehlendem Preis); §141 Abs 1 Z 7 "
        "(Ausscheiden unvollständiger/unbehebbarer Angebote) [CONFIRM-C8]; "
        "Certus-Hausregel: unbepreiste Pflichtposition = KO ohne Ausnahme "
        "(strenger als §127 Abs 1 Z 4)",
    },
    "R2": {
        "code": "COMPLETENESS_UNKNOWN_POSITION",
        "severity": Severity.KO,
        "domain": RuleDomain.COMPLETENESS,
        "rule_reference": "OENORM A 2063 (Positionsnummerierung); StructuredTender "
        "is the source of truth for position identity",
    },
    "R3": {
        "code": "OENORM_KURZTEXT_TOO_LONG",
        "severity": Severity.KO,
        "domain": RuleDomain.OENORM,
        "rule_reference": "OENORM A 2063 (Kurztext max 60 Zeichen) [CONFIRM-C4]",
    },
    "R4": {
        "code": "OENORM_QUANTITY_SCALE",
        "severity": Severity.KO,
        "domain": RuleDomain.OENORM,
        "rule_reference": "OENORM A 2063 (Menge: genau 3 Nachkommastellen) [CONFIRM-C5]",
    },
    "R5": {
        "code": "OENORM_Z_POSITION_MISSING_LANGTEXT",
        "severity": Severity.KO,
        "domain": RuleDomain.OENORM,
        "rule_reference": "OENORM A 2063 (Z-Positionen: frei formulierte Leistung braucht "
        "Leistungstext); T00 decision record; single-language langtext per C10",
    },
    "R6": {
        "code": "PROVENANCE_MISSING_CITATION",
        "severity": Severity.KO,
        "domain": RuleDomain.PROVENANCE,
        "rule_reference": "PRD Grounding: no citation = ungrounded = never downstream; "
        "spec/contracts/priced.py provenance rule",
    },
    "R7": {
        "code": "ARITHMETIC_QUOTE_DEVIATION",
        "severity": Severity.KO,
        "domain": RuleDomain.ARITHMETIC,
        "rule_reference": "priced.py line_total / provenance: a PricedLV price must equal "
        "the reconciled Preisspiegel selection or its source QuoteLine",
    },
    "R8": {
        "code": "ROUNDTRIP_PARSE",
        "severity": Severity.KO,
        "domain": RuleDomain.ROUNDTRIP,
        "rule_reference": "PRD rule 15 (round-trip or fail); dag.yaml T08",
    },
    "R9": {
        "code": "COMMERCIAL_UNIT_PRICE_OUTLIER",
        "severity": Severity.WARNING,
        "domain": RuleDomain.COMMERCIAL,
        "rule_reference": "BVergG price-examination duty (§137) [CONFIRM-C8]; OENORM "
        "A 2063 (Wertung); T06 preisspiegel.is_outlier",
    },
    "R10": {
        "code": "OENORM_Z_FLAG_STATE_SUSPECT",
        "severity": Severity.WARNING,
        "domain": RuleDomain.OENORM,
        "rule_reference": "OENORM A 2063 Z-Positionen numbering [CONFIRM-C2]",
    },
    "R11": {
        "code": "PROVENANCE_LOW_CONFIDENCE",
        "severity": Severity.WARNING,
        "domain": RuleDomain.PROVENANCE,
        "rule_reference": "spec/contracts/extraction.py REVIEW_CONFIDENCE_THRESHOLD; "
        "PRD Grounding (NEEDS_REVIEW)",
    },
    "R12": {
        "code": "OENORM_UNIT_MISMATCH",
        "severity": Severity.WARNING,
        "domain": RuleDomain.OENORM,
        "rule_reference": "OENORM A 2063 (Einheiten); T05 unit-verbatim principle "
        "(reply_wrong_units fixture)",
    },
    "R13": {
        "code": "COMMERCIAL_BINDE_FRIST_EXPIRED",
        "severity": Severity.WARNING,
        "domain": RuleDomain.COMMERCIAL,
        "rule_reference": "BVergG 2018 §131 (Zuschlagsfrist: Dauer, Bindungswirkung, "
        "Hemmung während Nachprüfungsverfahren); §127 Abs 2 (Angebotsbindungserklärung) "
        "[CONFIRM-C8, C11]",
    },
    "R14": {
        "code": "COMPLETENESS_UNPRICED_EVENTUAL",
        "severity": Severity.INFO,
        "domain": RuleDomain.COMPLETENESS,
        "rule_reference": "OENORM A 2063 practice: Eventualpositionen optional [CONFIRM-C7]",
    },
}

KO_RULES = [r for r, s in RULE_SPEC.items() if s["severity"] is Severity.KO]  # R1-R8
WARNING_RULES = [r for r, s in RULE_SPEC.items() if s["severity"] is Severity.WARNING]  # R9-R13
INFO_RULES = [r for r, s in RULE_SPEC.items() if s["severity"] is Severity.INFO]  # R14


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def _split(number: str) -> tuple[str, str, str, str, str, str | None]:
    n = number.removeprefix("Z")
    hg, og, lg, ug, rest = n.split(".", 4)
    if len(rest) > 2:
        ordinal, index = rest[:2], rest[2]
    else:
        ordinal, index = rest, None
    return hg, og, lg, ug, ordinal, index


def make_position(
    number: str,
    *,
    kurztext: str = "Position",
    langtext: str = "Beschreibung",
    quantity: str = "1.000",
    unit: str = "m3",
    item_type: ItemType = ItemType.GRUNDPOSITION,
    is_z_position: bool | None = None,
    zuschlag_basis: str | None = None,
    zuschlag_percent: str | None = None,
    **kw,
) -> Position:
    """A contract-valid Position whose position_number equals `number`."""
    hg, og, lg, ug, ordinal, index = _split(number)
    if is_z_position is None:
        is_z_position = number.startswith("Z")
    return Position(
        hauptgruppe=hg,
        obergruppe=og,
        leistungsgruppe=lg,
        unterleistungsgruppe=ug,
        ordinal=ordinal,
        index=index,
        kurztext=kurztext,
        langtext=langtext,
        quantity=quantity,
        unit=unit,
        item_type=item_type,
        is_z_position=is_z_position,
        zuschlag_basis=zuschlag_basis,
        zuschlag_percent=zuschlag_percent,
        **kw,
    )


def make_bypass_position(number: str, **kw) -> Position:
    """A Position built WITHOUT validation (model_construct) for backstop rules."""
    hg, og, lg, ug, ordinal, index = _split(number)
    base = {
        "hauptgruppe": hg,
        "obergruppe": og,
        "leistungsgruppe": lg,
        "unterleistungsgruppe": ug,
        "ordinal": ordinal,
        "index": index,
        "kurztext": "Position",
        "quantity": Decimal("1.000"),
        "unit": "m3",
        "item_type": ItemType.GRUNDPOSITION,
        "is_z_position": number.startswith("Z"),
        "langtext": "Beschreibung",
    }
    base.update(kw)
    return Position.model_construct(**base)


def make_priced_position(
    number: str,
    *,
    kurztext: str = "Position",
    quantity: str = "1.000",
    unit: str = "m3",
    unit_price: str = "10.00",
    item_type: ItemType = ItemType.GRUNDPOSITION,
    origin: PriceOrigin = PriceOrigin.SUPPLIER_QUOTE,
    source_quote_id: str | None = "quote1",
    citation: Citation | None = CITATION,
    confidence: float = 1.0,
    reviewed_by: str | None = None,
    **kw,
) -> PricedPosition:
    """A contract-valid PricedPosition."""
    return PricedPosition(
        position_number=number,
        kurztext=kurztext,
        quantity=quantity,
        unit=unit,
        unit_price=unit_price,
        item_type=item_type,
        origin=origin,
        source_quote_id=source_quote_id,
        citation=citation,
        confidence=confidence,
        reviewed_by=reviewed_by,
        **kw,
    )


def make_bypass_priced_position(number: str, **kw) -> PricedPosition:
    """A PricedPosition built WITHOUT validation for backstop rules."""
    base = {
        "position_number": number,
        "kurztext": "Position",
        "quantity": Decimal("1.000"),
        "unit": "m3",
        "unit_price": Decimal("10.00"),
        "item_type": ItemType.GRUNDPOSITION,
        "origin": PriceOrigin.SUPPLIER_QUOTE,
        "source_quote_id": "quote1",
        "citation": CITATION,
        "confidence": 1.0,
        "reviewed_by": None,
    }
    base.update(kw)
    return PricedPosition.model_construct(**base)


def make_tender(
    positions: list[Position], onlv_version: str | None = None, **kw
) -> StructuredTender:
    return StructuredTender(
        title="Testbau",
        source_document_id="src_tnd_0001",
        positions=positions,
        onlv_version=onlv_version,
        **kw,
    )


def make_plv(positions: list[PricedPosition], **kw) -> PricedLV:
    return PricedLV(
        tender_id="tnd_0001",
        source_document_id="src_tnd_0001",
        positions=positions,
        **kw,
    )


def make_report(violations: list[Violation], **kw) -> ComplianceReport:
    return ComplianceReport(
        tender_id="tnd_0001",
        subject_id="plv_0001",
        subject_type="PricedLV",
        violations=violations,
        **kw,
    )


def spec_violation(rule: str, **overrides) -> Violation:
    """A contract-valid Violation carrying exactly the spec'd rule metadata."""
    spec = RULE_SPEC[rule]
    data = {
        "code": spec["code"],
        "severity": spec["severity"],
        "domain": spec["domain"],
        "message": f"{spec['code']} fired",
        "rule_reference": spec["rule_reference"],
    }
    data.update(overrides)
    return Violation(**data)


# ---------------------------------------------------------------------------
# 1. Rule inventory: every code/severity/domain/rule_reference per rules.md
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rule", sorted(RULE_SPEC))
def test_rule_metadata_contract_valid(rule: str):
    spec = RULE_SPEC[rule]
    assert spec["code"]
    assert len(spec["code"]) <= 64
    assert spec["severity"] in Severity
    assert spec["domain"] in RuleDomain
    assert spec["rule_reference"]
    v = spec_violation(rule)
    assert v.code == spec["code"]
    assert v.severity is spec["severity"]
    assert v.domain is spec["domain"]
    assert v.rule_reference == spec["rule_reference"]
    assert v.is_blocking is (spec["severity"] is Severity.KO)


def test_rule_inventory_severity_split_is_exact():
    assert set(KO_RULES) == {"R1", "R2", "R3", "R4", "R5", "R6", "R7", "R8"}
    assert set(WARNING_RULES) == {"R9", "R10", "R11", "R12", "R13"}
    assert set(INFO_RULES) == {"R14"}
    assert set(KO_RULES) | set(WARNING_RULES) | set(INFO_RULES) == set(RULE_SPEC)


def test_rule_codes_match_code_pattern():
    import re

    for spec in RULE_SPEC.values():
        assert re.fullmatch(r"[A-Z0-9_.]+", spec["code"])


# ---------------------------------------------------------------------------
# R1 COMPLETENESS_UNPRICED_MANDATORY
# ---------------------------------------------------------------------------


def r1_missing(
    tender: StructuredTender, plv: PricedLV, unpriced_ids: list[str] | None
) -> list[str]:
    covered = {p.position_number for p in plv.positions}
    mandatory = [p for p in tender.positions if p.item_type is not ItemType.EVENTUALPOSITION]
    missing = [
        p
        for p in mandatory
        if p.position_number not in covered or (unpriced_ids and p.position_number in unpriced_ids)
    ]
    return [p.position_number for p in missing]


def test_r1_unpriced_grundposition_ko():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub"),
            make_position("01.01.02.01.01", kurztext="Beton"),
        ]
    )
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Aushub")])
    assert r1_missing(tender, plv, ["01.01.02.01.01"]) == ["01.01.02.01.01"]
    v = spec_violation(
        "R1",
        position_number="01.01.02.01.01",
        observed="no Einheitspreis",
        expected="unit_price set",
    )
    report = make_report([v])
    assert report.export_blocked is True
    assert report.passed is False
    with pytest.raises(ValueError, match="COMPLETENESS_UNPRICED_MANDATORY"):
        report.assert_exportable()


def test_r1_each_mandatory_type_kos():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Grund"),
            make_position(
                "01.01.01.01.03",
                kurztext="Zuschlag",
                item_type=ItemType.ZUSCHLAGSPOSITION,
                zuschlag_basis="01.01.01.01.01",
            ),
            make_position(
                "03.01.01.01.01",
                kurztext="Pauschal",
                item_type=ItemType.PAUSCHALPOSITION,
                unit="PA",
                quantity="1.000",
            ),
            make_position("Z02.01.01.01.02", kurztext="ZPosition", is_z_position=True),
        ]
    )
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Grund")])
    unpriced = ["01.01.01.01.03", "03.01.01.01.01", "Z02.01.01.01.02"]
    assert r1_missing(tender, plv, unpriced) == unpriced


def test_r1_eventualposition_not_r1():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub"),
            make_position(
                "01.01.02.01.01", kurztext="Reserve", item_type=ItemType.EVENTUALPOSITION
            ),
        ]
    )
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Aushub")])
    # The unpriced Eventualposition is optional -> NOT R1 (R14 INFO instead).
    assert r1_missing(tender, plv, ["01.01.02.01.01"]) == []


def test_r1_all_mandatory_priced_no_missing():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub"),
            make_position("01.01.02.01.01", kurztext="Beton"),
        ]
    )
    plv = make_plv(
        [
            make_priced_position("01.01.01.01.01", kurztext="Aushub"),
            make_priced_position("01.01.02.01.01", kurztext="Beton"),
        ]
    )
    assert r1_missing(tender, plv, None) == []
    # The code is still in rules_run even when no violation fired.
    report = make_report([], rules_run=["COMPLETENESS_UNPRICED_MANDATORY"])
    assert "COMPLETENESS_UNPRICED_MANDATORY" in report.rules_run


def test_r1_unpriced_ids_omitted_computed_from_difference():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub"),
            make_position("01.01.02.01.01", kurztext="Beton"),
        ]
    )
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Aushub")])
    computed = set(tender.position_numbers) - {p.position_number for p in plv.positions}
    assert computed == {"01.01.02.01.01"}


# ---------------------------------------------------------------------------
# R2 COMPLETENESS_UNKNOWN_POSITION
# ---------------------------------------------------------------------------


def r2_unknown(tender: StructuredTender, plv: PricedLV) -> list[str]:
    tender_numbers = set(tender.position_numbers)
    return [pp.position_number for pp in plv.positions if pp.position_number not in tender_numbers]


def test_r2_invented_position_ko():
    tender = make_tender([make_position("01.01.01.01.01", kurztext="Abbruch")])
    plv = make_plv(
        [
            make_priced_position("01.01.01.01.01", kurztext="Abbruch"),
            make_priced_position("99.99.99.99.99", kurztext="Erfunden"),
        ]
    )
    assert r2_unknown(tender, plv) == ["99.99.99.99.99"]
    v = spec_violation("R2", position_number="99.99.99.99.99")
    assert make_report([v]).export_blocked is True


def test_r2_z_prefix_lost_is_unknown():
    # Tender only has the bare number; the plv prices the Z-prefixed one.
    tender = make_tender([make_position("02.01.01.01.02", kurztext="Theke")])
    plv = make_plv([make_priced_position("Z02.01.01.01.02", kurztext="Theke")])
    assert r2_unknown(tender, plv) == ["Z02.01.01.01.02"]


def test_r2_all_numbers_resolve():
    tender = make_tender([make_position("01.01.01.01.01", kurztext="Aushub")])
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Aushub")])
    assert r2_unknown(tender, plv) == []


# ---------------------------------------------------------------------------
# R3 OENORM_KURZTEXT_TOO_LONG (backstop)
# ---------------------------------------------------------------------------


def test_r3_overlong_kurztext_fires():
    p = make_bypass_priced_position("01.01.01.01.01", kurztext="x" * (KURZTEXT_MAX_LEN + 1))
    assert len(p.kurztext) > KURZTEXT_MAX_LEN
    v = spec_violation("R3", position_number="01.01.01.01.01", field_path="positions[0].kurztext")
    assert make_report([v]).export_blocked is True


def test_r3_contract_rejects_overlong_kurztext():
    with pytest.raises(ValidationError):
        make_priced_position("01.01.01.01.01", kurztext="x" * (KURZTEXT_MAX_LEN + 1))


def test_r3_exactly_max_len_passes_contract():
    p = make_priced_position("01.01.01.01.01", kurztext="x" * KURZTEXT_MAX_LEN)
    assert len(p.kurztext) == KURZTEXT_MAX_LEN


def test_r3_empty_kurztext_does_not_trigger_rule():
    # len("") == 0 is not > 60, so the cap-guard rule never fires on empty.
    p = make_bypass_priced_position("01.01.01.01.01", kurztext="")
    assert len(p.kurztext) <= KURZTEXT_MAX_LEN
    # The empty-kurztext rejection lives in the tender Position type (Kurztext
    # min_length=1), so a Position with empty kurztext must not construct.
    with pytest.raises(ValidationError):
        make_position("01.01.01.01.01", kurztext="")


# ---------------------------------------------------------------------------
# R4 OENORM_QUANTITY_SCALE (backstop)
# ---------------------------------------------------------------------------


def _scale_breach(q: Decimal) -> bool:
    return not q.is_finite() or abs(q.as_tuple().exponent) != 3


def test_r4_quantity_scale_fires_on_1dp_4dp_nan():
    for q in (Decimal("12.5"), Decimal("12.5001"), Decimal("NaN")):
        p = make_bypass_priced_position("01.01.01.01.01", quantity=q)
        assert _scale_breach(p.quantity)
    v = spec_violation("R4", position_number="01.01.01.01.01", field_path="positions[0].quantity")
    assert make_report([v]).export_blocked is True


def test_r4_contract_rejects_scale_breaches():
    with pytest.raises(ValidationError):
        make_priced_position("01.01.01.01.01", quantity="12.5001")
    with pytest.raises(ValidationError):
        make_priced_position("01.01.01.01.01", quantity=Decimal("NaN"))


def test_r4_exactly_3dp_passes():
    assert make_priced_position("01.01.01.01.01", quantity="12.500").quantity == Decimal("12.500")
    assert make_priced_position("01.01.01.01.01", quantity="0.000").quantity == Decimal("0.000")


# ---------------------------------------------------------------------------
# R5 OENORM_Z_POSITION_MISSING_LANGTEXT (backstop, runs on the TENDER)
# ---------------------------------------------------------------------------


def _z_langtext_missing(p: Position) -> bool:
    return p.is_z_position and not (p.langtext and p.langtext.strip())


def test_r5_z_position_missing_langtext_fires():
    z_none = make_bypass_position("Z02.01.01.01.02", is_z_position=True, langtext=None)
    z_blank = make_bypass_position("Z02.01.01.01.02", is_z_position=True, langtext="   ")
    assert _z_langtext_missing(z_none)
    assert _z_langtext_missing(z_blank)
    v = spec_violation("R5", position_number="Z02.01.01.01.02")
    assert make_report([v]).export_blocked is True


def test_r5_contract_rejects_z_without_langtext():
    with pytest.raises(ValidationError):
        make_position("Z02.01.01.01.02", is_z_position=True, langtext=None)
    with pytest.raises(ValidationError):
        make_position("Z02.01.01.01.02", is_z_position=True, langtext="   ")


def test_r5_valid_z_and_non_z_pass():
    assert not _z_langtext_missing(
        make_position("Z02.01.01.01.02", is_z_position=True, langtext="Freitext")
    )
    assert not _z_langtext_missing(make_position("01.01.01.01.01", langtext=None))


# ---------------------------------------------------------------------------
# R6 PROVENANCE_MISSING_CITATION (backstop)
# ---------------------------------------------------------------------------


def _citation_missing(pp: PricedPosition) -> bool:
    return pp.origin is PriceOrigin.SUPPLIER_QUOTE and (
        pp.citation is None or pp.source_quote_id is None
    )


def test_r6_missing_citation_and_quote_id_fire():
    p1 = make_bypass_priced_position("01.01.01.01.01", citation=None, source_quote_id="quote1")
    p2 = make_bypass_priced_position("01.01.01.01.01", citation=CITATION, source_quote_id=None)
    assert _citation_missing(p1)
    assert _citation_missing(p2)
    v = spec_violation("R6", position_number="01.01.01.01.01", field_path="positions[0].citation")
    assert make_report([v]).export_blocked is True


def test_r6_contract_rejects_unprovenanced_quote_price():
    with pytest.raises(ValidationError):
        make_priced_position("01.01.01.01.01", citation=None)
    with pytest.raises(ValidationError):
        make_priced_position("01.01.01.01.01", source_quote_id=None)


def test_r6_historical_origin_routes_through_reviewed_by():
    p = make_priced_position(
        "01.01.01.01.01",
        origin=PriceOrigin.HISTORICAL,
        citation=None,
        reviewed_by="est@gc.example.com",
    )
    assert not _citation_missing(p)


# ---------------------------------------------------------------------------
# R7 ARITHMETIC_QUOTE_DEVIATION
# ---------------------------------------------------------------------------


def _selected_cell(row: PreisspiegelRow) -> PreisspiegelCell | None:
    if not row.selected_supplier_id:
        return None
    return next((c for c in row.cells if c.supplier_id == row.selected_supplier_id), None)


def test_r7_deviation_vs_preisspiegel_ko():
    plv = make_plv(
        [make_priced_position("01.01.01.01.01", kurztext="Traeger", unit_price="2250.00")]
    )
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="t",
        selected_supplier_id="s1",
        cells=[
            PreisspiegelCell(supplier_id="s1", quote_id="quote1", unit_price="2200.00"),
            PreisspiegelCell(supplier_id="s2", quote_id="quote2", unit_price="2300.00"),
        ],
    )
    pp = plv.positions[0]
    cell = _selected_cell(row)
    assert cell is not None and cell.unit_price != pp.unit_price
    v = spec_violation(
        "R7", position_number="01.01.01.01.01", observed="2250.00", expected="2200.00"
    )
    assert make_report([v]).export_blocked is True


def test_r7_equal_prices_no_deviation():
    plv = make_plv([make_priced_position("01.01.01.01.01", unit_price="2200.00")])
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="t",
        selected_supplier_id="s1",
        cells=[PreisspiegelCell(supplier_id="s1", quote_id="quote1", unit_price="2200.00")],
    )
    cell = _selected_cell(row)
    assert cell is not None and cell.unit_price == plv.positions[0].unit_price


def test_r7_selected_cell_unpriced_is_not_r7():
    # selected cell unit_price None -> the position is unpriced (R1's job), not a deviation.
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="t",
        selected_supplier_id="s1",
        cells=[PreisspiegelCell(supplier_id="s1", quote_id="quote1", unit_price=None)],
    )
    assert _selected_cell(row) is not None and _selected_cell(row).unit_price is None


def test_r7_deviation_vs_quote_line_ko():
    line = QuoteLine(
        position_number="01.01.01.01.01", unit_price="2200.00", confidence=0.9, citation=CITATION
    )
    quote = SupplierQuote(
        request_id="req1",
        token="T" * 40,
        tender_id="tnd_0001",
        package_id="pkg1",
        supplier_id="s1",
        source_document_id="src_quote_0001",
        status=QuoteStatus.PARSED,
        lines=[line],
    )
    plv = make_plv(
        [make_priced_position("01.01.01.01.01", unit_price="2250.00", source_quote_id="quote1")]
    )
    quote.quote_id = "quote1"
    pp = plv.positions[0]
    quote_line = next(line for line in quote.lines if line.position_number == pp.position_number)
    assert quote_line.unit_price != pp.unit_price
    # Without a preisspiegel but with quotes, R7 compares against the QuoteLine.


# ---------------------------------------------------------------------------
# R8 ROUNDTRIP_PARSE — reference oracle implemented from DESIGN.md §6
# ---------------------------------------------------------------------------


def compare_round_trip_ref(source: StructuredTender, reparsed: StructuredTender) -> list[Violation]:
    """Reference predicate for the round-trip rule (DESIGN.md §6, lines 148-167).

    Equivalent means ALL of: same position-number set; per position equal
    kurztext/quantity/unit/item_type/is_z_position; Z-langtext presence on both
    sides; same onlv_version; same set of group paths. Implemented independently
    here so the R8 contract surface can be verified without the implementation's code.
    """
    violations: list[Violation] = []

    def ko(number: str | None, observed: str, expected: str, message: str) -> None:
        violations.append(
            spec_violation(
                "R8", position_number=number, observed=observed, expected=expected, message=message
            )
        )

    src_by = {p.position_number: p for p in source.positions}
    rep_by = {p.position_number: p for p in reparsed.positions}

    # 1. same set of position_numbers (both directions).
    for num in sorted(set(src_by) - set(rep_by)):
        ko(num, "absent", "expected present", f"position {num} missing in reparse")
    for num in sorted(set(rep_by) - set(src_by)):
        ko(num, "unexpected present", "absent", f"position {num} not present in source")

    # 2. per-position equality of kurztext / quantity / unit / item_type / is_z_position.
    for num in sorted(set(src_by) & set(rep_by)):
        s, r = src_by[num], rep_by[num]
        if s.kurztext != r.kurztext:
            ko(num, r.kurztext, s.kurztext, f"kurztext differs for {num}")
        if s.quantity != r.quantity:
            ko(num, str(r.quantity), str(s.quantity), f"quantity differs for {num}")
        if s.unit != r.unit:
            ko(num, r.unit, s.unit, f"unit differs for {num}")
        if s.item_type is not r.item_type:
            ko(num, r.item_type.value, s.item_type.value, f"item_type differs for {num}")
        if s.is_z_position != r.is_z_position:
            ko(num, str(r.is_z_position), str(s.is_z_position), f"Z flag differs for {num}")
        # 3. Z-langtext presence must survive.
        if s.is_z_position and s.langtext and not (r.langtext and r.langtext.strip()):
            ko(
                num,
                "Z-langtext missing in reparse",
                "Z-langtext present",
                f"Z-langtext dropped for {num}",
            )

    # 4. same onlv_version.
    if source.onlv_version != reparsed.onlv_version:
        ko(None, str(reparsed.onlv_version), str(source.onlv_version), "onlv_version mismatch")

    # 5. same set of group paths.
    src_paths = {p.group_path for p in source.positions}
    rep_paths = {p.group_path for p in reparsed.positions}
    for path in sorted(src_paths - rep_paths, key=str):
        ko(None, "absent", ".".join(path), f"group path {'.'.join(path)} missing in reparse")
    for path in sorted(rep_paths - src_paths, key=str):
        ko(None, "unexpected", "absent", f"group path {'.'.join(path)} not present in source")

    return violations


def _round_trip_source() -> StructuredTender:
    return make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub", quantity="10.000", unit="m3"),
            make_position("01.01.02.01.01", kurztext="Beton", quantity="5.000", unit="m3"),
            make_position(
                "Z02.01.01.01.02",
                kurztext="ZPosition",
                quantity="1.000",
                unit="PA",
                is_z_position=True,
            ),
        ],
        onlv_version="1.0",
    )


def test_r8_identical_tenders_no_violation():
    src = _round_trip_source()
    assert compare_round_trip_ref(src, src.model_copy(deep=True)) == []


def test_r8_missing_position():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions = [p for p in rep.positions if p.position_number != "01.01.02.01.01"]
    vs = compare_round_trip_ref(src, rep)
    # The missing position also removes its group path, so a second R8 KO fires
    # for the hierarchy difference; the position-level KO is what we assert.
    assert all(
        v.code == "ROUNDTRIP_PARSE"
        and v.severity is Severity.KO
        and v.domain is RuleDomain.ROUNDTRIP
        for v in vs
    )
    missing = [v for v in vs if v.position_number == "01.01.02.01.01"]
    assert len(missing) == 1
    assert missing[0].observed == "absent"


def test_r8_extra_position():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions.append(make_position("04.01.01.01.01", kurztext="Extra"))
    vs = compare_round_trip_ref(src, rep)
    assert all(v.code == "ROUNDTRIP_PARSE" for v in vs)
    extra = [v for v in vs if v.position_number == "04.01.01.01.01"]
    assert len(extra) == 1
    assert extra[0].observed == "unexpected present"


def test_r8_quantity_mismatch():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions = [
        make_position(
            p.position_number,
            kurztext=p.kurztext,
            quantity="12.600" if p.position_number == "01.01.01.01.01" else str(p.quantity),
            unit=p.unit,
            item_type=p.item_type,
            is_z_position=p.is_z_position,
        )
        for p in rep.positions
    ]
    vs = compare_round_trip_ref(src, rep)
    assert len(vs) == 1
    assert vs[0].position_number == "01.01.01.01.01"
    assert vs[0].observed == "12.600" and vs[0].expected == "10.000"


def test_r8_unit_mismatch():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions = [
        make_position(
            p.position_number,
            kurztext=p.kurztext,
            quantity=str(p.quantity),
            unit="m2" if p.position_number == "01.01.01.01.01" else p.unit,
            item_type=p.item_type,
            is_z_position=p.is_z_position,
        )
        for p in rep.positions
    ]
    vs = compare_round_trip_ref(src, rep)
    assert len(vs) == 1 and vs[0].position_number == "01.01.01.01.01"
    assert vs[0].observed == "m2" and vs[0].expected == "m3"


def test_r8_kurztext_mismatch():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions = [
        make_position(
            p.position_number,
            kurztext="Geaendert" if p.position_number == "01.01.01.01.01" else p.kurztext,
            quantity=str(p.quantity),
            unit=p.unit,
            item_type=p.item_type,
            is_z_position=p.is_z_position,
        )
        for p in rep.positions
    ]
    vs = compare_round_trip_ref(src, rep)
    assert len(vs) == 1 and vs[0].position_number == "01.01.01.01.01"
    assert vs[0].observed == "Geaendert" and vs[0].expected == "Aushub"


def test_r8_onlv_version_mismatch():
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.onlv_version = "1.1"
    vs = compare_round_trip_ref(src, rep)
    assert len(vs) == 1
    assert vs[0].position_number is None
    assert vs[0].observed == "1.1" and vs[0].expected == "1.0"


def test_r8_z_langtext_dropped():
    src = _round_trip_source()
    rep = StructuredTender.model_construct(
        title="Testbau",
        source_document_id="src_tnd_0001",
        onlv_version="1.0",
        positions=[
            make_position("01.01.01.01.01", kurztext="Aushub", quantity="10.000", unit="m3"),
            make_position("01.01.02.01.01", kurztext="Beton", quantity="5.000", unit="m3"),
            make_bypass_position(
                "Z02.01.01.01.02",
                kurztext="ZPosition",
                quantity=Decimal("1.000"),
                unit="PA",
                is_z_position=True,
                langtext=None,
            ),
        ],
    )
    vs = compare_round_trip_ref(src, rep)
    dropped = [v for v in vs if v.position_number == "Z02.01.01.01.02"]
    assert len(dropped) == 1
    assert "Z-langtext" in dropped[0].message


def test_r8_z_flag_dropped_is_detected():
    # Dropping the Z flag changes the number, so the position sets diverge.
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.positions = [
        make_position("02.01.01.01.02", kurztext="ZPosition", quantity="1.000", unit="PA")
        if p.position_number == "Z02.01.01.01.02"
        else p
        for p in rep.positions
    ]
    vs = compare_round_trip_ref(src, rep)
    assert any(v.position_number == "Z02.01.01.01.02" for v in vs)


def test_r8_any_violation_blocks_export():
    _vs = compare_round_trip_ref(_round_trip_source(), _round_trip_source())
    src = _round_trip_source()
    rep = _round_trip_source()
    rep.onlv_version = "9.9"
    report = make_report(compare_round_trip_ref(src, rep))
    assert report.export_blocked is True
    with pytest.raises(ValueError, match="ROUNDTRIP_PARSE"):
        report.assert_exportable()


# ---------------------------------------------------------------------------
# R9 COMMERCIAL_UNIT_PRICE_OUTLIER
# ---------------------------------------------------------------------------


def _median(quoted: list[Decimal]) -> Decimal:
    return sorted(quoted)[len(quoted) // 2]


def _r9_fires(row: PreisspiegelRow) -> bool:
    quoted = [c.unit_price for c in row.cells if c.unit_price is not None]
    cell = _selected_cell(row)
    if cell is None or cell.unit_price is None:
        return False
    if not quoted or len(quoted) < 3:
        return False
    return cell.is_outlier or cell.unit_price > 2 * _median(quoted)


def test_r9_outlier_warning_fires():
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="m3",
        selected_supplier_id="s3",
        cells=[
            PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="10.00"),
            PreisspiegelCell(supplier_id="s2", quote_id="q2", unit_price="12.00"),
            PreisspiegelCell(supplier_id="s3", quote_id="q3", unit_price="25.00"),
        ],
    )
    assert _r9_fires(row)
    v = spec_violation("R9", position_number="01.01.01.01.01")
    assert v.severity is Severity.WARNING
    assert make_report([v]).export_blocked is False


def test_r9_is_outlier_flag_fires():
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="m3",
        selected_supplier_id="s1",
        cells=[
            PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="15.00", is_outlier=True),
            PreisspiegelCell(supplier_id="s2", quote_id="q2", unit_price="14.00"),
            PreisspiegelCell(supplier_id="s3", quote_id="q3", unit_price="16.00"),
        ],
    )
    assert _r9_fires(row)


def test_r9_within_spread_no_fire():
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="m3",
        selected_supplier_id="s1",
        cells=[
            PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="11.00"),
            PreisspiegelCell(supplier_id="s2", quote_id="q2", unit_price="12.00"),
            PreisspiegelCell(supplier_id="s3", quote_id="q3", unit_price="13.00"),
        ],
    )
    assert not _r9_fires(row)


def test_r9_few_quoted_cells_no_fire():
    row = PreisspiegelRow(
        position_number="01.01.01.01.01",
        quantity="1.000",
        unit="m3",
        selected_supplier_id="s1",
        cells=[
            PreisspiegelCell(supplier_id="s1", quote_id="q1", unit_price="100.00"),
            PreisspiegelCell(supplier_id="s2", quote_id="q2", unit_price="10.00"),
        ],
    )
    assert not _r9_fires(row)  # 1-2 quoted cells => no peer spread to judge against.


# ---------------------------------------------------------------------------
# R10 OENORM_Z_FLAG_STATE_SUSPECT
# ---------------------------------------------------------------------------


def _r10_suspect(plv: PricedLV, tender: StructuredTender) -> list[str]:
    suspect = []
    for pp in plv.positions:
        if not pp.position_number.startswith("Z"):
            continue
        t = tender.by_number(pp.position_number)
        if t is None or t.is_z_position is not True:
            suspect.append(pp.position_number)
    return suspect


def test_r10_z_prefix_resolving_to_non_z_warns():
    # plv prices Z02.01.01.01.02 but the tender only declares the bare number
    # (Z flag lost upstream) -> suspect, and only a WARNING.
    tender = make_tender([make_position("02.01.01.01.02", kurztext="Theke")])
    plv = make_plv([make_priced_position("Z02.01.01.01.02", kurztext="Theke")])
    assert _r10_suspect(plv, tender) == ["Z02.01.01.01.02"]
    v = spec_violation("R10", position_number="Z02.01.01.01.02")
    assert v.severity is Severity.WARNING
    assert make_report([v]).export_blocked is False


def test_r10_consistent_z_flag_no_warning():
    tender = make_tender([make_position("Z02.01.01.01.02", kurztext="Theke", is_z_position=True)])
    plv = make_plv([make_priced_position("Z02.01.01.01.02", kurztext="Theke")])
    assert _r10_suspect(plv, tender) == []


# ---------------------------------------------------------------------------
# R11 PROVENANCE_LOW_CONFIDENCE
# ---------------------------------------------------------------------------


def _r11_fires(pp: PricedPosition) -> bool:
    return pp.confidence < REVIEW_CONFIDENCE_THRESHOLD and pp.reviewed_by is None


def test_r11_low_confidence_unreviewed_warns():
    p = make_priced_position("01.01.01.01.01", confidence=0.72, reviewed_by=None)
    assert p.confidence < REVIEW_CONFIDENCE_THRESHOLD
    assert _r11_fires(p)
    v = spec_violation("R11", position_number="01.01.01.01.01")
    assert v.severity is Severity.WARNING
    assert make_report([v]).export_blocked is False


def test_r11_reviewed_low_confidence_no_fire():
    p = make_priced_position("01.01.01.01.01", confidence=0.72, reviewed_by="est@gc.example.com")
    assert not _r11_fires(p)


def test_r11_high_confidence_and_default_no_fire():
    assert not _r11_fires(make_priced_position("01.01.01.01.01", confidence=0.90))
    assert not _r11_fires(make_priced_position("01.01.01.01.01"))  # default 1.0


# ---------------------------------------------------------------------------
# R12 OENORM_UNIT_MISMATCH
# ---------------------------------------------------------------------------


def _r12_mismatches(plv: PricedLV, tender: StructuredTender) -> list[str]:
    mismatches = []
    for pp in plv.positions:
        t = tender.by_number(pp.position_number)
        if t is not None and pp.unit.upper() != t.unit.upper():
            mismatches.append(pp.position_number)
    return mismatches


def test_r12_unit_mismatch_warns():
    tender = make_tender([make_position("01.01.01.01.01", kurztext="Boden", unit="m3")])
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Boden", unit="m2")])
    assert _r12_mismatches(plv, tender) == ["01.01.01.01.01"]
    v = spec_violation("R12", position_number="01.01.01.01.01")
    assert v.severity is Severity.WARNING
    assert make_report([v]).export_blocked is False


def test_r12_case_insensitive_match():
    tender = make_tender([make_position("01.01.01.01.01", kurztext="Pflaster", unit="PA")])
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Pflaster", unit="pa")])
    assert _r12_mismatches(plv, tender) == []


def test_r12_match_no_warning():
    tender = make_tender([make_position("01.01.01.01.01", kurztext="Boden", unit="m3")])
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Boden", unit="m3")])
    assert _r12_mismatches(plv, tender) == []


# ---------------------------------------------------------------------------
# R13 COMMERCIAL_BINDE_FRIST_EXPIRED
# ---------------------------------------------------------------------------


def _make_quote(valid_until, received_at) -> SupplierQuote:
    return SupplierQuote(
        request_id="req1",
        token="T" * 40,
        tender_id="tnd_0001",
        package_id="pkg1",
        supplier_id="s1",
        source_document_id="src_quote_0001",
        valid_until=valid_until,
        received_at=received_at,
    )


def _r13_expired(quote: SupplierQuote, now: datetime) -> bool:
    return quote.valid_until is not None and quote.valid_until < now


def test_r13_bindefrist_expired_warns():
    now = datetime.now(UTC)
    quote = _make_quote(valid_until=now - timedelta(days=1), received_at=now - timedelta(days=10))
    assert _r13_expired(quote, now)
    v = spec_violation("R13", position_number=None)
    assert v.severity is Severity.WARNING
    report = make_report([v])
    assert report.export_blocked is False
    report.assert_exportable()


def test_r13_future_bindefrist_no_fire():
    now = datetime.now(UTC)
    quote = _make_quote(valid_until=now + timedelta(days=1), received_at=now - timedelta(days=10))
    assert not _r13_expired(quote, now)


def test_r13_no_bindefrist_no_fire():
    now = datetime.now(UTC)
    quote = _make_quote(valid_until=None, received_at=now - timedelta(days=1))
    assert not _r13_expired(quote, now)


# ---------------------------------------------------------------------------
# R14 COMPLETENESS_UNPRICED_EVENTUAL
# ---------------------------------------------------------------------------


def _r14_unpriced_eventual(tender: StructuredTender, plv: PricedLV, unpriced_ids) -> list[str]:
    covered = {p.position_number for p in plv.positions}
    return [
        p.position_number
        for p in tender.positions
        if p.item_type is ItemType.EVENTUALPOSITION
        and (p.position_number not in covered or p.position_number in (unpriced_ids or []))
    ]


def test_r14_unpriced_eventual_is_info():
    tender = make_tender(
        [
            make_position("01.01.01.01.01", kurztext="Aushub"),
            make_position(
                "01.01.02.01.01", kurztext="Reserve", item_type=ItemType.EVENTUALPOSITION
            ),
        ]
    )
    plv = make_plv([make_priced_position("01.01.01.01.01", kurztext="Aushub")])
    assert _r14_unpriced_eventual(tender, plv, ["01.01.02.01.01"]) == ["01.01.02.01.01"]
    v = spec_violation("R14", position_number="01.01.02.01.01")
    assert v.severity is Severity.INFO
    assert not v.is_blocking
    report = make_report([v])
    assert report.passed is True
    assert report.export_blocked is False
    assert report.summary()["INFO"] == 1
    report.assert_exportable()


def test_r14_priced_eventual_no_fire():
    tender = make_tender(
        [make_position("01.01.02.01.01", kurztext="Reserve", item_type=ItemType.EVENTUALPOSITION)]
    )
    plv = make_plv([make_priced_position("01.01.02.01.01", kurztext="Reserve")])
    assert _r14_unpriced_eventual(tender, plv, None) == []


# ---------------------------------------------------------------------------
# Cross-rule gate semantics (the "one rule that matters": a KO blocks export)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("rule", KO_RULES)
def test_ko_blocks_export(rule: str):
    v = spec_violation(rule, message=f"{RULE_SPEC[rule]['code']} fired")
    report = make_report([v])
    assert report.export_blocked is True
    assert report.passed is False
    assert report.summary()["KO"] == 1
    assert report.ko_violations == [v]
    with pytest.raises(ValueError, match=RULE_SPEC[rule]["code"]):
        report.assert_exportable()


@pytest.mark.parametrize("rule", KO_RULES)
def test_ko_cannot_be_acknowledged(rule: str):
    spec = RULE_SPEC[rule]
    with pytest.raises(ValidationError):
        Violation(
            code=spec["code"],
            severity=Severity.KO,
            domain=spec["domain"],
            message="m",
            rule_reference=spec["rule_reference"],
            acknowledged_by="human@gc.example.com",
        )


@pytest.mark.parametrize("rule", WARNING_RULES)
def test_warning_can_be_acknowledged(rule: str):
    v = spec_violation(rule)
    acknowledged = v.model_copy(update={"acknowledged_by": "human@gc.example.com"})
    assert acknowledged.acknowledged_by == "human@gc.example.com"
    report = make_report([acknowledged])
    assert report.unacknowledged_warnings == []
    assert report.passed is True


def test_warnings_and_info_alone_do_not_block():
    vs = [spec_violation(r) for r in WARNING_RULES + INFO_RULES]
    report = make_report(vs)
    assert report.export_blocked is False
    assert report.passed is True
    report.assert_exportable()
    assert report.summary() == {"KO": 0, "WARNING": len(WARNING_RULES), "INFO": len(INFO_RULES)}


def test_report_by_severity_round_trip():
    vs = [spec_violation(r) for r in ["R1", "R9", "R14"]]
    report = make_report(vs)
    assert report.by_severity(Severity.KO) == [vs[0]]
    assert report.warnings == [vs[1]]
    assert report.summary() == {"KO": 1, "WARNING": 1, "INFO": 1}


# ---------------------------------------------------------------------------
# Fixtures consistency: every ko fixture's expected rule matches the frozen spec
# ---------------------------------------------------------------------------

KO_FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "ko"
KO_SCENARIOS = [
    "ko_r1_unpriced_grundposition",
    "ko_r2_invented_position",
    "ko_r3_kurztext_overlong",
    "ko_r4_quantity_scale",
    "ko_r5_z_position_missing_langtext",
    "ko_r6_missing_citation",
    "ko_r7_quote_deviation",
    "ko_r8_roundtrip_mismatch",
]


@pytest.mark.parametrize("scenario", KO_SCENARIOS)
def test_ko_fixture_expected_matches_rule_inventory(scenario: str):
    scenario_json = json.loads((KO_FIXTURE_DIR / f"{scenario}.json").read_text(encoding="utf-8"))
    expected_json = json.loads(
        (KO_FIXTURE_DIR / f"expected_{scenario}.json").read_text(encoding="utf-8")
    )
    rule = scenario_json["rule"]
    assert scenario_json["code"] == RULE_SPEC[rule]["code"]
    triggered = expected_json["triggered_rule"]
    assert triggered["rule"] == rule
    assert triggered["code"] == RULE_SPEC[rule]["code"]
    assert triggered["severity"] == RULE_SPEC[rule]["severity"].value
    assert triggered["domain"] == RULE_SPEC[rule]["domain"].value
    assert triggered["rule_reference"] == RULE_SPEC[rule]["rule_reference"]
    assert expected_json["export_blocked"] is True
    assert expected_json["assert_exportable_raises"] is True


def test_all_ko_fixtures_present_one_per_r1_r8():
    for scenario in KO_SCENARIOS:
        assert (KO_FIXTURE_DIR / f"{scenario}.json").is_file()
        assert (KO_FIXTURE_DIR / f"expected_{scenario}.json").is_file()
    assert len(KO_SCENARIOS) >= 8
