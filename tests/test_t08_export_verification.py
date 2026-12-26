"""T08: Export-time verification tests (round-trip + price-survival gate).

Drives the T09 -> T08 verify path inside the orchestrator's ``export()``:
the exported .ONLV must re-parse to an equivalent StructuredTender and every
PricedLV price must survive to the cent BEFORE the pipeline records EXPORTED
or writes any file. A KO (``ROUNDTRIP_PARSE``) halts the pipeline and the
export is refused.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from decimal import Decimal

import pytest

from core.orchestration import PipelineStage
from core.orchestration.errors import ExportBlockedError
from domains.construction.export_onlv import export_onlv, verify_export
from domains.construction.parser_onlv import parse_onlv
from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity, Violation
from spec.contracts.ledger import Event, read_entries
from tests.test_t10_orchestrator import make_pipeline, run_to_reconciled

# ---------------------------------------------------------------------------
# XML corruption helpers (deterministic, no network, no LLM)
# ---------------------------------------------------------------------------


def _serialize(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=False)


def _corrupt_price(xml: str, *, new_price: str = "999,99") -> str:
    """Patch the first <Einheitspreis> (01.01.03.01.01) in the exported XML."""
    root = ET.fromstring(xml)
    ep = root.find(".//Einheitspreis")
    assert ep is not None, "exported XML must carry <Einheitspreis>"
    ep.text = new_price
    return _serialize(root)


def _drop_position(xml: str) -> str:
    """Remove the first <Position> element (01.01.03.01.01) entirely."""
    root = ET.fromstring(xml)
    pos = root.find(".//Position")
    assert pos is not None
    parent = next(el for el in root.iter() if pos in el)
    parent.remove(pos)
    return _serialize(root)


# ---------------------------------------------------------------------------
# verify_export (unit level)
# ---------------------------------------------------------------------------


class TestVerifyExport:
    def test_clean_fixture_passes(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        xml = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        assert verify_export(xml, pipe.tender, pipe.priced_lv) == []

    def test_round_trip_identity_through_full_path(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        xml = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        reparsed = parse_onlv(xml, source_document_id=pipe.tender.source_document_id).tender
        assert reparsed.position_numbers == pipe.tender.position_numbers
        for orig, recon in zip(
            sorted(pipe.tender.positions, key=lambda p: p.position_number),
            sorted(reparsed.positions, key=lambda p: p.position_number),
            strict=True,
        ):
            assert orig.kurztext == recon.kurztext
            assert orig.quantity == recon.quantity
            assert orig.unit == recon.unit
            assert orig.item_type == recon.item_type
            assert orig.is_z_position == recon.is_z_position
        assert reparsed.onlv_version == pipe.tender.onlv_version

    def test_corrupted_price_reported_as_ko(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        real = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        violations = verify_export(_corrupt_price(real), pipe.tender, pipe.priced_lv)
        price_violations = [v for v in violations if v.observed == "999.99"]
        assert price_violations, violations
        v = price_violations[0]
        assert v.code == "ROUNDTRIP_PARSE"
        assert v.severity is Severity.KO
        assert v.domain is RuleDomain.ROUNDTRIP
        assert v.position_number == "01.01.03.01.01"
        assert v.expected == "8.50"

    def test_dropped_position_reported_as_ko(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        real = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        violations = verify_export(_drop_position(real), pipe.tender, pipe.priced_lv)
        assert violations
        assert all(v.severity is Severity.KO for v in violations)
        assert all(v.domain is RuleDomain.ROUNDTRIP for v in violations)
        assert any(v.position_number == "01.01.03.01.01" for v in violations)

    def test_unreparseable_output_is_a_ko_not_a_raise(self, tmp_path):
        """An export that cannot be re-parsed at all must come back as KO
        violations, never as a raw parser error."""
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        garbage = '<?xml version="1.0" encoding="UTF-8"?>\n<ONLV><Kopf>'
        violations = verify_export(garbage, pipe.tender, pipe.priced_lv)
        assert len(violations) == 1
        v = violations[0]
        assert v.code == "ROUNDTRIP_PARSE"
        assert v.severity is Severity.KO
        assert v.domain is RuleDomain.ROUNDTRIP
        assert v.expected == "reparseable .ONLV"
        assert v.observed, "the parser error must be surfaced as observed"

    def test_z_basis_stripped_export_is_a_ko_not_a_raise(self):
        """Regression: an exported Zuschlag-on-Z file whose <Basis> lost the
        Z prefix used to raise a raw validation error from the reparse."""
        from spec.contracts.tender import ItemType
        from tests.test_t09_export_onlv import _pos, _tender

        base = _pos(
            ordinal="01",
            kurztext="Spezialpflaster",
            is_z_position=True,
            lb_reference=None,
            langtext="Natursteinpflaster Granit 8cm verlegen",
        )
        zuschlag = _pos(
            ordinal="02",
            kurztext="Zuschlag",
            item_type=ItemType.ZUSCHLAGSPOSITION,
            lb_reference=None,
            is_z_position=True,
            langtext="Zuschlag auf Spezialpflaster",
            zuschlag_basis="Z01.01.01.01.01",
            zuschlag_percent=Decimal("5.00"),
        )
        tender = _tender([base, zuschlag])
        tender.onlv_version = "A2063"
        xml = export_onlv(tender)
        assert "<Basis>Z01.01.01.01.01</Basis>" in xml
        assert verify_export(xml, tender) == []


# ---------------------------------------------------------------------------
# Orchestrator wiring: verification runs BEFORE EXPORTED
# ---------------------------------------------------------------------------


class TestPipelineWiring:
    def test_clean_export_records_export_report_and_exported(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        xml = pipe.export()
        assert pipe.stage is PipelineStage.EXPORTED
        assert pipe.export_violations == []
        assert pipe.export_report is not None
        assert pipe.export_report.passed is True
        assert pipe.export_report.subject_type == "onlv_export"
        assert pipe.export_report.rules_run == ["R8"]
        reparsed = parse_onlv(xml).tender
        assert reparsed.position_numbers == pipe.tender.position_numbers

    def test_corrupted_price_halts_export(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        real = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: _corrupt_price(real),
        )
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert pipe.stage is PipelineStage.HALTED
        assert pipe.export_xml is None, "a failed verification must not report an exported file"
        assert pipe.export_report is not None
        assert pipe.export_report.export_blocked is True
        assert pipe.export_violations, "the KO must be surfaced"
        assert all(v.code == "ROUNDTRIP_PARSE" for v in pipe.export_violations)
        v = next(v for v in pipe.export_violations if v.observed == "999.99")
        assert v.severity is Severity.KO
        assert v.domain is RuleDomain.ROUNDTRIP

    def test_structural_corruption_halts_export(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        real = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: _drop_position(real),
        )
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert pipe.stage is PipelineStage.HALTED
        assert pipe.export_xml is None
        assert pipe.export_report.export_blocked is True
        assert any(v.position_number == "01.01.03.01.01" for v in pipe.export_violations)

    def test_blocked_verification_never_writes_output(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        real = export_onlv(pipe.tender, priced_lv=pipe.priced_lv)
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: _corrupt_price(real),
        )
        out = tmp_path / "blocked.onlv"
        with pytest.raises(ExportBlockedError):
            pipe.export(source=out)
        assert pipe.stage is PipelineStage.HALTED
        assert not out.exists(), "no output may be written before the verification passes"

    def test_unreparseable_output_halts_with_decision_and_no_file(self, tmp_path, monkeypatch):
        """A deliberately un-reparseable export must HALT the pipeline with a
        DECISION ledger entry and never write a file (audit-silent failures
        are impossible)."""
        pipe = run_to_reconciled(make_pipeline(tmp_path))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        garbage = '<?xml version="1.0" encoding="UTF-8"?>\n<ONLV><Kopf>'
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: garbage,
        )
        out = tmp_path / "unreparseable.onlv"
        with pytest.raises(ExportBlockedError):
            pipe.export(source=out)
        assert pipe.stage is PipelineStage.HALTED
        assert pipe.export_xml is None
        assert not out.exists(), "an unverified output must never be written"
        assert pipe.export_report is not None
        assert pipe.export_report.export_blocked is True
        assert pipe.export_violations, "the parse KO must be surfaced"
        assert all(v.code == "ROUNDTRIP_PARSE" for v in pipe.export_violations)
        entries = read_entries(pipe.ledger_path)
        last = entries[-1]
        assert last.event is Event.DECISION
        assert "HALTED" in last.summary
        assert "ROUNDTRIP_PARSE" in last.summary


# ---------------------------------------------------------------------------
# The gate: assert_exportable on an onlv_export report
# ---------------------------------------------------------------------------


class TestAssertExportableGate:
    def test_ko_report_blocks_assert_exportable(self):
        report = ComplianceReport(
            tender_id="tnd_1",
            subject_id="exp_1",
            subject_type="onlv_export",
            rules_run=["R8"],
            violations=[
                Violation(
                    code="ROUNDTRIP_PARSE",
                    severity=Severity.KO,
                    domain=RuleDomain.ROUNDTRIP,
                    message="price does not survive the round trip",
                    position_number="01.01.01.01.01",
                    observed="999,99",
                    expected="8.50",
                )
            ],
        )
        assert report.export_blocked is True
        assert report.passed is False
        with pytest.raises(ValueError):
            report.assert_exportable()

    def test_warning_only_report_passes(self):
        report = ComplianceReport(
            tender_id="tnd_1",
            subject_id="exp_1",
            subject_type="onlv_export",
            violations=[
                Violation(
                    code="COMMERCIAL_UNIT_PRICE_OUTLIER",
                    severity=Severity.WARNING,
                    domain=RuleDomain.COMMERCIAL,
                    message="price is an outlier",
                    position_number="01.01.01.01.01",
                )
            ],
        )
        assert report.export_blocked is False
        report.assert_exportable()
