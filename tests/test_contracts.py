"""Contract-layer guard tests.

These do NOT test features. They assert that the frozen invariants actually
reject bad data, so that T01..T09 can rely on them.
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError

from spec.contracts.base import Citation
from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity, Violation
from spec.contracts.extraction import (
    ExtractedField,
    ExtractionResult,
    GroundingStatus,
    SourceFormat,
)
from spec.contracts.ledger import (
    Event,
    LedgerEntry,
    ModelTier,
    Role,
    Status,
    TaskGraph,
    TaskNode,
)
from spec.contracts.packaging import (
    PackageLine,
    Trade,
    TradePackage,
    TradePackageSet,
)
from spec.contracts.priced import PricedLV, PricedPosition, PriceOrigin, line_total
from spec.contracts.supplier import PriceRequest, RequestStatus, Supplier, new_token
from spec.contracts.tender import (
    Hierarchy,
    HierarchyLevel,
    HierarchyNode,
    ItemType,
    Position,
    StructuredTender,
)

CITATION = Citation(source_document_id="doc1", page=3, clause="LG 01/ULG 02")


def make_position(**overrides) -> Position:
    data = {
        "hauptgruppe": "01",
        "obergruppe": "01",
        "leistungsgruppe": "02",
        "unterleistungsgruppe": "03",
        "ordinal": "04",
        "kurztext": "Stahlbeton C25/30 liefern und einbauen",
        "quantity": "12.500",
        "unit": "m3",
    }
    data.update(overrides)
    return Position(**data)


# -- OENORM position rules -------------------------------------------------


def test_kurztext_60_chars_is_the_hard_limit():
    assert make_position(kurztext="x" * 60).kurztext == "x" * 60
    with pytest.raises(ValidationError):
        make_position(kurztext="x" * 61)


def test_kurztext_must_be_single_line():
    with pytest.raises(ValidationError):
        make_position(kurztext="line one\nline two")


def test_quantity_is_normalised_to_exactly_three_decimals():
    assert make_position(quantity="12.5").quantity == Decimal("12.500")
    assert str(make_position(quantity=7).quantity) == "7.000"
    # Austrian decimal comma is accepted.
    assert make_position(quantity="1.234,5").quantity == Decimal("1234.500")


def test_quantity_rejects_more_than_three_decimals():
    with pytest.raises(ValidationError):
        make_position(quantity="12.5001")


def test_item_type_enum_is_closed():
    with pytest.raises(ValidationError):
        make_position(item_type="Regieposition")


def test_z_position_requires_langtext_and_forbids_lb_reference():
    z = make_position(is_z_position=True, langtext="Frei formulierte Leistung ...")
    assert z.position_number.startswith("Z")
    with pytest.raises(ValidationError):
        make_position(is_z_position=True)
    with pytest.raises(ValidationError):
        make_position(is_z_position=True, langtext="txt", lb_reference="LB-HB 020")


def test_zuschlagsposition_needs_a_basis():
    with pytest.raises(ValidationError):
        make_position(item_type=ItemType.ZUSCHLAGSPOSITION)
    ok = make_position(item_type=ItemType.ZUSCHLAGSPOSITION, zuschlag_basis="01.01.02.03.01")
    assert ok.zuschlag_basis == "01.01.02.03.01"


def test_pauschalposition_is_one_pa():
    with pytest.raises(ValidationError):
        make_position(item_type=ItemType.PAUSCHALPOSITION, unit="m2", quantity="1.000")
    ok = make_position(item_type=ItemType.PAUSCHALPOSITION, unit="PA", quantity="1.000")
    assert ok.unit == "PA"


def test_eventualposition_is_excluded_from_the_total():
    assert make_position(item_type=ItemType.EVENTUALPOSITION).counts_toward_total is False
    assert make_position().counts_toward_total is True


def test_position_number_format():
    assert make_position().position_number == "01.01.02.03.04"
    assert make_position(index="A").position_number == "01.01.02.03.04A"
    assert make_position().oenorm_short_number == "020304"


# -- Hierarchy -------------------------------------------------------------


def test_hierarchy_is_five_levels_and_positions_are_level_five():
    assert HierarchyLevel.POSITION == 5
    with pytest.raises(ValidationError):
        HierarchyNode(
            level=HierarchyLevel.POSITION,
            path=("01", "01", "02", "03", "04"),
            bezeichnung="nope",
        )


def test_hierarchy_rejects_orphans():
    with pytest.raises(ValidationError):
        Hierarchy(
            nodes=[
                HierarchyNode(level=HierarchyLevel.OBERGRUPPE, path=("01", "01"), bezeichnung="OG")
            ]
        )


def full_hierarchy() -> Hierarchy:
    return Hierarchy(
        nodes=[
            HierarchyNode(level=1, path=("01",), bezeichnung="Hochbau"),
            HierarchyNode(level=2, path=("01", "01"), bezeichnung="Rohbau"),
            HierarchyNode(level=3, path=("01", "01", "02"), bezeichnung="Betonarbeiten"),
            HierarchyNode(level=4, path=("01", "01", "02", "03"), bezeichnung="Ortbeton"),
        ]
    )


def make_tender() -> StructuredTender:
    return StructuredTender(
        title="Neubau Buerogebaeude Linz",
        source_document_id="doc1",
        hierarchy=full_hierarchy(),
        positions=[make_position(), make_position(ordinal="05", kurztext="Schalung")],
    )


def test_tender_rejects_position_outside_declared_hierarchy():
    with pytest.raises(ValidationError):
        StructuredTender(
            title="x",
            source_document_id="doc1",
            hierarchy=full_hierarchy(),
            positions=[make_position(unterleistungsgruppe="99")],
        )


def test_tender_rejects_duplicate_position_numbers():
    with pytest.raises(ValidationError):
        StructuredTender(
            title="x",
            source_document_id="doc1",
            hierarchy=full_hierarchy(),
            positions=[make_position(), make_position()],
        )


# -- Extraction grounding --------------------------------------------------


def test_field_without_citation_is_ungrounded_and_unusable():
    field = ExtractedField[str](name="menge", value="12.500", confidence=0.99)
    assert field.status is GroundingStatus.UNGROUNDED
    assert field.is_grounded is False
    assert field.is_usable is False
    with pytest.raises(ValueError):
        field.require_grounded()


def test_low_confidence_grounded_field_needs_review():
    field = ExtractedField[str](name="menge", value="12.500", confidence=0.4, citation=CITATION)
    assert field.status is GroundingStatus.NEEDS_REVIEW
    assert field.is_grounded is True
    assert field.is_usable is False
    assert field.require_grounded() == "12.500"


def test_extraction_result_excludes_ungrounded_from_downstream():
    result = ExtractionResult(
        source_document_id="doc1",
        source_format=SourceFormat.PDF,
        fields=[
            ExtractedField[str](name="ok", value="a", confidence=0.95, citation=CITATION),
            ExtractedField[str](name="guess", value="b", confidence=0.99),
        ],
    )
    assert result.usable_values() == {"ok": "a"}
    assert [f.name for f in result.ungrounded()] == ["guess"]
    assert result.is_fully_grounded is False


# -- Packaging -------------------------------------------------------------


def test_a_position_cannot_be_in_two_packages():
    def pkg(pid: str) -> TradePackage:
        return TradePackage(
            package_id=pid,
            tender_id="t1",
            trade=Trade.BETON,
            name="Beton",
            lines=[PackageLine(position_number="01.01.02.03.04")],
        )

    with pytest.raises(ValidationError):
        TradePackageSet(tender_id="t1", packages=[pkg("p1"), pkg("p2")])


# -- Supplier / outreach ---------------------------------------------------


def test_supplier_uid_and_contactability():
    s = Supplier(name="Beton GmbH", email="office@beton.example.com", uid_number="atu12345678")
    assert s.uid_number == "ATU12345678"
    assert s.is_contactable is True
    assert Supplier(name="No mail").is_contactable is False
    with pytest.raises(ValidationError):
        Supplier(name="Bad UID", uid_number="DE123456789")


def test_price_request_token_is_long_and_lifecycle_is_enforced():
    req = PriceRequest(tender_id="t1", package_id="p1", supplier_id="s1")
    assert len(req.token) >= 32
    assert len(new_token()) >= 32
    with pytest.raises(ValidationError):
        PriceRequest(tender_id="t1", package_id="p1", supplier_id="s1", status=RequestStatus.SENT)


# -- Priced ----------------------------------------------------------------


def make_priced(**overrides) -> PricedPosition:
    data = {
        "position_number": "01.01.02.03.04",
        "kurztext": "Stahlbeton C25/30",
        "quantity": "12.500",
        "unit": "m3",
        "unit_price": "180.00",
        "source_quote_id": "qte1",
        "citation": CITATION,
    }
    data.update(overrides)
    return PricedPosition(**data)


def test_quoted_price_requires_provenance_and_citation():
    with pytest.raises(ValidationError):
        make_priced(citation=None)
    with pytest.raises(ValidationError):
        make_priced(source_quote_id=None)


def test_estimate_price_requires_human_signoff():
    with pytest.raises(ValidationError):
        make_priced(origin=PriceOrigin.ESTIMATE, source_quote_id=None, citation=None)
    ok = make_priced(
        origin=PriceOrigin.ESTIMATE,
        source_quote_id=None,
        citation=None,
        reviewed_by="estimator@gc.example.com",
    )
    assert ok.origin is PriceOrigin.ESTIMATE


def test_line_total_and_sums_exclude_eventualpositionen():
    assert line_total(Decimal("12.500"), Decimal("180.00")) == Decimal("2250.00")
    lv = PricedLV(
        tender_id="t1",
        source_document_id="doc1",
        positions=[
            make_priced(),
            make_priced(
                position_number="01.01.02.03.05",
                item_type=ItemType.EVENTUALPOSITION,
                unit_price="100.00",
                quantity="1.000",
            ),
        ],
    )
    assert lv.nettosumme == Decimal("2250.00")
    assert lv.eventual_summe == Decimal("100.00")
    assert lv.umsatzsteuer == Decimal("450.00")
    assert lv.bruttosumme == Decimal("2700.00")
    assert lv.is_approved is False


# -- Compliance ------------------------------------------------------------


def make_violation(severity: Severity, code: str = "TEST_RULE") -> Violation:
    return Violation(code=code, severity=severity, domain=RuleDomain.OENORM, message="boom")


def test_ko_blocks_export_and_cannot_be_acknowledged():
    report = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[make_violation(Severity.WARNING), make_violation(Severity.KO)],
    )
    assert report.export_blocked is True
    assert report.passed is False
    with pytest.raises(ValueError):
        report.assert_exportable()
    with pytest.raises(ValidationError):
        Violation(code="X", severity=Severity.KO, message="m", acknowledged_by="someone")


def test_warnings_alone_do_not_block_export():
    report = ComplianceReport(
        tender_id="t1",
        subject_id="plv1",
        subject_type="PricedLV",
        violations=[make_violation(Severity.WARNING), make_violation(Severity.INFO)],
    )
    assert report.export_blocked is False
    report.assert_exportable()
    assert report.summary() == {"KO": 0, "WARNING": 1, "INFO": 1}


# -- Ledger ----------------------------------------------------------------


def test_ledger_entry_round_trips_jsonl():
    entry = LedgerEntry(
        task_id="T00",
        agent_id="architect",
        model="test",
        role=Role.ARCHITECT,
        event=Event.COMPLETED,
        summary="did a thing",
        decisions=["chose X"],
        next_actions=["T01: import StructuredTender"],
        citations=["spec/contracts/tender.py:1"],
    )
    assert LedgerEntry.from_jsonl(entry.to_jsonl()).id == entry.id


def test_failed_entry_must_carry_an_error():
    with pytest.raises(ValidationError):
        LedgerEntry(
            task_id="T01",
            agent_id="w1",
            model="m",
            role=Role.WORKER,
            event=Event.FAILED,
            summary="broke",
        )


def test_task_graph_detects_cycles_and_unknown_deps():
    def node(tid: str, deps: list[str]) -> TaskNode:
        return TaskNode(
            id=tid,
            title=tid,
            depends_on=deps,
            acceptance_criteria=["done"],
            model_tier=ModelTier.LIGHT,
        )

    with pytest.raises(ValidationError):
        TaskGraph(tasks=[node("T01", ["T02"]), node("T02", ["T01"])])
    with pytest.raises(ValidationError):
        TaskGraph(tasks=[node("T01", ["T99"])])

    graph = TaskGraph(tasks=[node("T00", []), node("T01", ["T00"])])
    assert [t.id for t in graph.ready()] == ["T00"]
    graph.tasks[0].status = Status.COMPLETED
    assert [t.id for t in graph.ready()] == ["T01"]


# -- Frozen-ness -----------------------------------------------------------


def test_unknown_fields_are_rejected_everywhere():
    with pytest.raises(ValidationError):
        make_position(unbekanntes_feld="x")


# -- Repo-level guards -----------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_dependency_stack_stays_light():
    """Heavy ML deps must not sneak into the contract layer."""
    text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    deps_block = text.split("dependencies = [", 1)[1].split("]", 1)[0]
    for forbidden in ("docling", "torch", "transformers", "paddleocr", "unstructured"):
        assert forbidden not in deps_block, f"forbidden dependency {forbidden}"
    for required in ("pydantic", "fastapi", "pyyaml"):
        assert required in deps_block
