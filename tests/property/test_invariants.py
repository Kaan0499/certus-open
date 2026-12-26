"""WS-S1 — Property-based invariant testing (Hypothesis).

Proves the engine's core promises across thousands of random inputs:

1. Round-trip identity: parse(export(tender)) == tender (R8 equivalence) on the
   supported domain (non-indexed positions, version "A2063").
2. Compliance soundness: any KO violation => export_blocked=True; a fully-clean
   PricedLV is always exportable.
3. Grounding integrity: grounded lines carry resolvable citations; ungrounded
   lines are excluded from usable_values(); a fabricated citation never grounds.
4. Selection safety: the Preisspiegel auto-selects only the cheapest
   ABOVE-threshold grounded offer; below-threshold rows stay unselected.
5. Partition invariant: packaging puts every position in exactly one package or
   unassigned — no overlap, no omission.

The five stress-pass engine findings (A/B/C/D/E) have been FIXED; their
former canaries now run as ordinary passing tests below (the xfail markers
were removed when the fixes landed). See tests/property/FINDINGS.md for the
post-fix status.

Run:  .venv/Scripts/python.exe -m pytest tests/property/ -q
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from core.orchestration import Pipeline
from core.orchestration.pipeline import PipelineStage
from domains.construction.compliance import compare_round_trip, run_rulebook
from domains.construction.export_onlv import export_onlv, verify_export
from domains.construction.packaging import package_trade_positions
from domains.construction.parser_onlv import parse_onlv
from domains.construction.reconcile import build_preisspiegel, build_priced_lv
from spec.contracts.base import Citation
from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.extraction import (
    ExtractedField,
    ExtractionResult,
    GroundingStatus,
    SourceFormat,
)
from spec.contracts.ledger import read_entries
from spec.contracts.tender import ItemType

from .generators import (
    tender_strategy,
)

MAX_EXAMPLES = 150
SETTINGS = settings(max_examples=MAX_EXAMPLES, deadline=20_000, derandomize=True)

# The domain the engine TODAY round-trips losslessly.
SUPPORTED = {"max_positions": 8, "index_ok": False, "version": "A2063"}


# ---------------------------------------------------------------------------
# 1. Round-trip identity
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED))
def test_round_trip_identity_parse_export(tender):
    """parse(export(tender)) is R8-equivalent to the original tender on the
    supported domain (no Positionsindex, version declared)."""
    xml = export_onlv(tender)
    reparsed = parse_onlv(xml, source_document_id=tender.source_document_id).tender
    violations = compare_round_trip(tender, reparsed)
    assert violations == [], [
        f"{v.message} (observed={v.observed}, expected={v.expected})" for v in violations
    ]


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED, include_zuschlag=True))
def test_round_trip_identity_with_zuschlag(tender):
    """A Zuschlagsposition (basis + percent) survives the export round-trip."""
    xml = export_onlv(tender)
    reparsed = parse_onlv(xml, source_document_id=tender.source_document_id).tender
    violations = compare_round_trip(tender, reparsed)
    assert violations == []


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED))
def test_round_trip_preserves_every_position_number(tender):
    """No position is silently dropped, renamed, or invented.

    NOTE: strict LIST order is intentionally NOT asserted — the T09 exporter
    writes hierarchy-grouped XML (standard A2063 structure), so the re-parsed
    list is ordered by group path, not by input insertion order. The invariant
    that matters is: the multiset of position numbers is identical and every
    surviving position is field-for-field identical (checked via R8).
    """
    xml = export_onlv(tender)
    reparsed = parse_onlv(xml, source_document_id=tender.source_document_id).tender
    assert set(tender.position_numbers) == set(reparsed.position_numbers)
    assert sorted(tender.position_numbers) == sorted(reparsed.position_numbers)
    # every reparsed position must correspond 1:1 to an original (R8 covers
    # field identity; here we only guard against drop/rename/invent)
    assert len(reparsed.positions) == len(tender.positions)


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED))
def test_round_trip_price_survives_to_the_cent(tender):
    """A PricedLV exported into the XML survives re-parse to the cent (T08)."""
    from spec.contracts.supplier import QuoteLine, SupplierQuote

    quotes = []
    for pos in tender.positions:
        quotes.append(
            SupplierQuote(
                request_id="req_xxx",
                token="tok_" + "x" * 40,
                tender_id=tender.tender_id,
                package_id="pkg_xxx",
                supplier_id="sup_00000001",
                status="parsed",
                currency="EUR",
                lines=[
                    QuoteLine(
                        position_number=pos.position_number,
                        unit_price=Decimal("12.34"),
                        # the supplier restates the LV unit — required since
                        # the D7 hard veto never auto-selects a unit-less quote
                        unit=pos.unit,
                        confidence=1.0,
                        citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                    )
                ],
                source_document_id="src_xxx",
                source_format="pdf",
            )
        )
    pss = build_preisspiegel(tender, quotes, tender_id=tender.tender_id, package_ids=[])
    plv, unpriced = build_priced_lv(tender, pss, source_document_id=tender.source_document_id)
    assert unpriced == []
    xml = export_onlv(tender, priced_lv=plv)
    violations = verify_export(xml, tender, plv)
    assert violations == [], [
        f"{v.message} (observed={v.observed}, expected={v.expected})" for v in violations
    ]


# ---------------------------------------------------------------------------
# 1b. KNOWN FINDINGS (round-trip) — pinned, strict xfails
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(tender=tender_strategy(max_positions=4, index_ok=True, version="A2063", min_indexed=1))
def test_round_trip_preserves_indexed_positions(tender):
    """An indexed position (01.01.01.01.01A) must survive the round-trip.

    FINDING A regression: the exporter now serialises ``Idx`` alongside the
    ordinal, so the Positionsindex is preserved and R8 reports no mismatch.
    """
    xml = export_onlv(tender)
    reparsed = parse_onlv(xml, source_document_id=tender.source_document_id).tender
    violations = compare_round_trip(tender, reparsed)
    assert violations == [], [
        f"{v.message} (observed={v.observed}, expected={v.expected})" for v in violations
    ]


@settings(SETTINGS)
@given(tender=tender_strategy(max_positions=4, index_ok=False, version=None))
def test_round_trip_preserves_absent_version(tender):
    """A tender with onlv_version=None must round-trip (R8 compares versions).

    FINDING B regression: the exporter writes the version attribute only when
    declared, so None stays None symmetrically and R8 agrees.
    """
    xml = export_onlv(tender)
    reparsed = parse_onlv(xml, source_document_id=tender.source_document_id).tender
    violations = compare_round_trip(tender, reparsed)
    assert violations == []


# ---------------------------------------------------------------------------
# 2. Compliance soundness
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED))
def test_clean_priced_lv_never_blocks_export(tender):
    """A fully-clean PricedLV (all mandatory priced, cited) => export_blocked False."""
    from spec.contracts.supplier import QuoteLine, SupplierQuote

    quotes = []
    for pos in tender.positions:
        quotes.append(
            SupplierQuote(
                request_id="req_xxx",
                token="tok_" + "x" * 40,
                tender_id=tender.tender_id,
                package_id="pkg_xxx",
                supplier_id="sup_00000001",
                status="parsed",
                currency="EUR",
                lines=[
                    QuoteLine(
                        position_number=pos.position_number,
                        unit_price=Decimal("12.34"),
                        # restated LV unit — the D7 veto never auto-selects
                        # a unit-less quote cell
                        unit=pos.unit,
                        confidence=1.0,
                        citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                    )
                ],
                source_document_id="src_xxx",
                source_format="pdf",
            )
        )
    pss = build_preisspiegel(tender, quotes, tender_id=tender.tender_id)
    plv, unpriced = build_priced_lv(tender, pss, source_document_id=tender.source_document_id)
    assert unpriced == [] or all(
        tender.by_number(num).item_type is ItemType.EVENTUALPOSITION for num in unpriced
    )
    report = run_rulebook(
        plv, tender=tender, unpriced_ids=unpriced, preisspiegel=pss, quotes=quotes
    )
    assert report.export_blocked is False
    report.assert_exportable()  # must not raise


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED, min_eventual=1, min_other=1))
def test_r1_unpriced_mandatory_blocks_export(tender):
    """R1: leaving mandatory positions unpriced (partial coverage) blocks export."""
    from spec.contracts.supplier import QuoteLine, SupplierQuote

    # Quote ONLY the Eventualpositionen -> every Grundposition is unpriced.
    eventual = [p for p in tender.positions if p.item_type is ItemType.EVENTUALPOSITION]
    quotes = [
        SupplierQuote(
            request_id="req_xxx",
            token="tok_" + "x" * 40,
            tender_id=tender.tender_id,
            package_id="pkg_xxx",
            supplier_id="sup_00000001",
            status="parsed",
            currency="EUR",
            lines=[
                QuoteLine(
                    position_number=pos.position_number,
                    unit_price=Decimal("12.34"),
                    # restated LV unit — the D7 veto never auto-selects a
                    # unit-less quote cell
                    unit=pos.unit,
                    confidence=1.0,
                    citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                )
            ],
            source_document_id="src_xxx",
            source_format="pdf",
        )
        for pos in eventual
    ]
    pss = build_preisspiegel(tender, quotes, tender_id=tender.tender_id)
    plv, unpriced = build_priced_lv(tender, pss, source_document_id=tender.source_document_id)
    mandatory_unpriced = [
        num for num in unpriced if tender.by_number(num).item_type is not ItemType.EVENTUALPOSITION
    ]
    assert mandatory_unpriced, "test setup broken: expected unpriced mandatory positions"
    report = run_rulebook(
        plv, tender=tender, unpriced_ids=unpriced, preisspiegel=pss, quotes=quotes
    )
    assert report.export_blocked is True
    codes = {v.code for v in report.ko_violations}
    assert "COMPLETENESS_UNPRICED_MANDATORY" in codes


@settings(SETTINGS)
@given(tender=tender_strategy(**SUPPORTED))
def test_r2_invented_position_blocks_export(tender):
    """R2: an invented position number in the PricedLV blocks export."""
    from pydantic import ValidationError

    from spec.contracts.priced import PricedLV, PricedPosition, PriceOrigin

    try:
        plv = PricedLV(
            tender_id=tender.tender_id,
            source_document_id=tender.source_document_id,
            positions=[
                PricedPosition(
                    position_number="99.99.99.99.99",
                    kurztext="erfundene Position",
                    quantity=Decimal("1.000"),
                    unit="m2",
                    unit_price=Decimal("1.00"),
                    origin=PriceOrigin.SUPPLIER_QUOTE,
                    source_quote_id="qte_xxx",
                    citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                )
            ],
        )
    except ValidationError:
        pytest.skip("contract rejected the invented position at construction")
    report = run_rulebook(plv, tender=tender, unpriced_ids=[], preisspiegel=None)
    assert report.export_blocked is True
    assert "COMPLETENESS_UNKNOWN_POSITION" in {v.code for v in report.ko_violations}


# ---------------------------------------------------------------------------
# 2b. KNOWN FINDING (compliance path) — zero-coverage crash
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(tender=tender_strategy(max_positions=4, index_ok=False, version="A2063"))
def test_zero_coverage_returns_empty_priced_lv(tender):
    """A tender with zero quotes must reconcile to an empty PricedLV + unpriced.

    FINDING C regression: build_priced_lv returns an unvalidated empty
    PricedLV sentinel (model_construct) + unpriced_ids instead of crashing
    with a raw ValidationError; the T07 gate still blocks export via R1.
    """
    pss = build_preisspiegel(tender, [], tender_id=tender.tender_id)
    plv, unpriced = build_priced_lv(tender, pss, source_document_id=tender.source_document_id)
    assert plv.positions == []
    assert set(unpriced) == set(tender.position_numbers)


# ---------------------------------------------------------------------------
# 2c. KNOWN FINDING (audit path) — ledger summary overflow at scale
# ---------------------------------------------------------------------------


class _BlockedGateReport:
    """A minimal stand-in for the compliance gate's report: blocked, with
    enough KO violations to overflow a naive summary (real violation IDs are
    ``new_id('vio')`` = 36 chars; ~250 of them exceed the 8000-char cap)."""

    export_blocked = True

    def __init__(self) -> None:
        self.ko_violations = [
            Violation(
                code="COMPLETENESS_UNPRICED_MANDATORY",
                severity=Severity.KO,
                domain=RuleDomain.OENORM,
                message="unpriced mandatory position",
            )
            for _ in range(250)
        ]

    def summary(self) -> dict:
        return {"blocked": True, "ko": len(self.ko_violations)}


def test_t07_ledger_summary_stays_within_schema_budget(tmp_path):
    """The pipeline's OWN audit append must never crash it.

    FINDING E regression: drives the real ``run_compliance_gate`` (and its
    real ``_append`` -> ``LedgerEntry`` write) with a blocked report carrying
    250 KO violations (realistic for a ~2500-position tender). The HALTED
    summary now carries bounded per-code counts ("R1×250") instead of the full
    violation-ID list, so the ledger append stays within
    ``LedgerEntry.summary`` max_length=8000 and the pipeline audits cleanly.
    """
    pipe = Pipeline(
        pipeline_id="pin-finding-e",
        ledger_path=tmp_path / "ledger.jsonl",
        # NOTE: run_compliance_gate passes priced_lv POSITIONALLY - a
        # ``lambda **_kw`` would raise TypeError (pin satisfied for the wrong
        # reason, and it could never XPASS when the engine is fixed).
        rulebook_call=lambda *_a, **_kw: _BlockedGateReport(),
    )
    # Fast-forward the state machine to the gate (the finding is about the
    # gate's own audit append, not about reaching it).
    pipe.stage = PipelineStage.RECONCILED
    pipe.run_compliance_gate()
    assert pipe.stage is PipelineStage.HALTED
    # The audit append must have succeeded AND stayed within the schema cap.
    entries = read_entries(tmp_path / "ledger.jsonl")
    assert entries, "the gate must have written an audit entry"
    last = entries[-1]
    assert len(last.summary) <= 8000, (
        f"FINDING E regression: audit summary is {len(last.summary)} chars (cap 8000)"
    )
    assert "COMPLETENESS_UNPRICED_MANDATORYx250" in last.summary


# ---------------------------------------------------------------------------
# 3. Grounding integrity
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(
    fields=st.lists(
        st.builds(
            ExtractedField,
            name=st.text(alphabet="abc_", min_size=3, max_size=20),
            value=st.one_of(
                st.text(min_size=1, max_size=40),
                st.integers(),
                # finite only: Decimal('NaN') == Decimal('NaN') raises
                # InvalidOperation, which falsifies the equality assert
                st.decimals(allow_nan=False, allow_infinity=False),
            ),
            confidence=st.floats(min_value=0.0, max_value=1.0),
            citation=st.one_of(
                st.none(),
                st.builds(
                    Citation,
                    source_document_id=st.text(min_size=3, max_size=10),
                    page=st.integers(min_value=1, max_value=10),
                    clause=st.one_of(st.none(), st.text(min_size=1, max_size=6)),
                ),
            ),
        ),
        min_size=0,
        max_size=8,
        # the ExtractionResult contract rejects duplicate field names
        unique_by=lambda f: f.name,
    )
)
def test_grounding_integrity_extraction_result(fields):
    """Only citation-bearing fields are grounded and usable; ungrounded are
    excluded from usable_values() and never reported as grounded."""
    result = ExtractionResult(
        source_document_id="src_xxx",
        source_format=SourceFormat.PDF,
        fields=fields,
    )
    grounded_names = {f.name for f in result.grounded()}
    usable = result.usable_values()
    for field in fields:
        if field.citation is not None:
            assert field.name in grounded_names
            assert field.status in (
                GroundingStatus.GROUNDED,
                GroundingStatus.NEEDS_REVIEW,
            )
            if field.status is GroundingStatus.GROUNDED:
                assert field.name in usable
                assert usable[field.name] == field.value
        else:
            assert field.name not in grounded_names
            assert field.name not in usable
            assert field.status is GroundingStatus.UNGROUNDED
            with pytest.raises(ValueError):
                field.require_grounded()


@settings(SETTINGS)
@given(
    fabricated=st.builds(
        Citation,
        source_document_id=st.text(min_size=3, max_size=10),
        page=st.integers(min_value=1, max_value=100),
        clause=st.just("L9999"),  # a line that cannot exist
        snippet=st.text(min_size=5, max_size=60),
    )
)
def test_fabricated_citation_never_resolves(fabricated):
    """A fabricated citation (page/clause pointing nowhere) never resolves to a
    source line — the grounding rail rejects it, not the model."""
    from domains.construction.response_ingest.extractor import parse_docling_export

    source = parse_docling_export(
        "# DOCLING_EXPORT\nsource_document_id: src_xxx\nsource_format: pdf\n"
        "---- page 1 ----\n01.01.01.01.01  Aushub  10,000 m3 8,50\n"
    )
    resolved = source.resolve(
        page=fabricated.page, clause=fabricated.clause, snippet=fabricated.snippet
    )
    assert resolved is None


# ---------------------------------------------------------------------------
# 4. Selection safety
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(
    tender=tender_strategy(max_positions=6, index_ok=False, version="A2063"),
    low_conf=st.booleans(),
)
def test_preisspiegel_selects_only_cheapest_above_threshold(tender, low_conf):
    """The Preisspiegel auto-selects only the cheapest ABOVE-threshold grounded
    offer; a below-threshold row is never silently picked (flows to unpriced)."""
    from spec.contracts.supplier import QuoteLine, SupplierQuote

    conf = 0.9 if not low_conf else 0.6
    quotes = []
    for supplier_id in ("sup_00000001", "sup_00000002"):
        for pos in tender.positions:
            quotes.append(
                SupplierQuote(
                    request_id=f"req_{supplier_id}",
                    token="tok_" + "x" * 40,
                    tender_id=tender.tender_id,
                    package_id="pkg_xxx",
                    supplier_id=supplier_id,
                    status="parsed",
                    currency="EUR",
                    lines=[
                        QuoteLine(
                            position_number=pos.position_number,
                            unit_price=Decimal(f"{10 + int(supplier_id[-1])}.00"),
                            # restated LV unit — the D7 veto never
                            # auto-selects a unit-less quote cell
                            unit=pos.unit,
                            confidence=conf,
                            citation=Citation(source_document_id="src_xxx", page=1, clause="L1"),
                        )
                    ],
                    source_document_id="src_xxx",
                    source_format="pdf",
                )
            )
    pss = build_preisspiegel(tender, quotes, tender_id=tender.tender_id)
    for row in pss.rows:
        quoted = [c for c in row.cells if c.unit_price is not None]
        if not quoted:
            assert row.selected_supplier_id is None
            continue
        cheapest = min(quoted, key=lambda c: c.unit_price)
        if cheapest.confidence >= 0.75:
            assert row.selected_supplier_id == cheapest.supplier_id
            assert cheapest.unit_price == min(c.unit_price for c in quoted)
        else:
            assert row.selected_supplier_id is None, (
                f"below-threshold cheapest {cheapest.unit_price} "
                f"(conf {cheapest.confidence}) was silently auto-selected"
            )
        if row.selected_supplier_id is not None:
            sel = next(c for c in row.cells if c.supplier_id == row.selected_supplier_id)
            assert sel.unit_price == min(c.unit_price for c in quoted)


# ---------------------------------------------------------------------------
# 5. Partition invariant
# ---------------------------------------------------------------------------


@settings(SETTINGS)
@given(tender=tender_strategy(max_positions=15, include_zuschlag=True))
def test_packaging_partition_invariant(tender):
    """Every position lands in exactly one package or unassigned — no overlap,
    no omission, no invention."""
    package_set = package_trade_positions(tender)
    all_numbers = set(tender.position_numbers)
    covered = package_set.covered_positions  # property, not method
    unassigned = set(package_set.unassigned)

    assert covered.isdisjoint(unassigned)
    assert covered | unassigned == all_numbers
    assert covered <= all_numbers and unassigned <= all_numbers

    from spec.contracts.tender import ItemType as _IT

    for pos in tender.positions:
        if pos.item_type is _IT.ZUSCHLAGSPOSITION and pos.zuschlag_basis in covered:
            pkg_of_basis = next(
                pkg for pkg in package_set.packages if pos.zuschlag_basis in pkg.position_numbers
            )
            assert pos.position_number in pkg_of_basis.position_numbers
