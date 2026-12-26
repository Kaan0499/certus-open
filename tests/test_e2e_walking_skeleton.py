"""E2E: walking-skeleton integration test (full pipeline, REAL rulebook).

Drives a fixture .ONLV through the FULL orchestrator pipeline with the real
T07 rulebook (``run_rulebook``) and the recorded, prompt-driven model path
for T05 (no ML runtime, no network):

    parse (T01) -> package (T02) -> match (T03) -> dispatch (T04) ->
    ingest fixture reply (T05) -> reconcile/Preisspiegel (T06) ->
    compliance gate (T07 run_rulebook) -> human confirm ->
    export priced .ONLV (T09 with T08 verification inside).

Both gate outcomes are proven with the REAL rulebook (not the fake used by
the T10 orchestrator unit suite):

  * clean fixture (multi_level.onlv, fully quoted)
    -> gate passes, export is refused until confirm_human, and after the
       human confirmation the exported .ONLV round-trips cleanly (T08
       passes, pipeline stage EXPORTED);
  * KO fixture (e2e_ko_r1_unpriced.onlv, one mandatory Grundposition left
    unquoted by the recorded reply)
    -> R1 COMPLETENESS_UNPRICED_MANDATORY fires, the pipeline HALTS, the
       violations are surfaced and the T09 exporter is never called.

The audit trail is asserted by reading the ledger file back with
``spec.contracts.ledger.read_entries``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from core.orchestration.errors import (
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineStateError,
)
from domains.construction.compliance import RULE_CODES, run_rulebook
from domains.construction.compliance.rulebook import R1, R8
from domains.construction.export_onlv import verify_export
from domains.construction.parser_onlv import parse_onlv
from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity
from spec.contracts.ledger import Event, read_entries
from spec.contracts.priced import PricedLV
from tests.test_t10_orchestrator import (
    ONLV,
    REPLY_TEXT,
    build_suppliers,
    prompt_driven_model_call,
)

ROOT = Path(__file__).resolve().parent.parent
KO_ONLV = ROOT / "tests/fixtures/onlv/e2e_ko_r1_unpriced.onlv"

#: The mandatory Grundposition of KO_ONLV the recorded reply does not price.
KO_UNPRICED_POSITION = "01.01.03.01.02"


def partial_quote_model_call(system: str, user: str) -> str:
    """Recorded proposal for every disclosed position EXCEPT one mandatory one.

    Wraps the shared prompt-driven fake LLM and drops the line for
    ``KO_UNPRICED_POSITION``, leaving that position unpriced in T06 so the
    real rulebook's R1 fires in T07.
    """
    raw = prompt_driven_model_call(system, user)
    proposal = json.loads(raw)
    proposal["lines"] = [
        line for line in proposal["lines"] if line["position_number"] != KO_UNPRICED_POSITION
    ]
    return json.dumps(proposal, ensure_ascii=False)


def make_real_pipeline(tmp_path, *, model_call=prompt_driven_model_call) -> Pipeline:
    """A Pipeline wired to the REAL T07 rulebook (no fakes)."""
    return Pipeline(
        pipeline_id="pipe_e2e_real",
        ledger_path=tmp_path / "ledger.jsonl",
        rulebook_call=run_rulebook,
        model_call=model_call,
        market="de",  # full rulebook incl. R15-R18 at the T07 gate
    )


def drive_to_reconciled(
    pipeline: Pipeline,
    onlv: Path = ONLV,
    *,
    source_document_id: str = "doc_onlv_001",
) -> Pipeline:
    """Advance the pipeline through T01..T06 (no gate, no export)."""
    pipeline.ingest(onlv, source_document_id=source_document_id)
    pipeline.package()
    suppliers = build_suppliers(pipeline)
    pipeline.match(suppliers)
    pipeline.dispatch(suppliers)
    pipeline.ingest_replies(
        [ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipeline.requests]
    )
    pipeline.reconcile()
    return pipeline


# ---------------------------------------------------------------------------
# Clean path: real rulebook -> human confirmation -> verified export
# ---------------------------------------------------------------------------


class TestCleanPath:
    def test_full_pipeline_clean_fixture_exports_after_human_confirm(self, tmp_path):
        pipe = make_real_pipeline(tmp_path)
        drive_to_reconciled(pipe)

        # T01..T06 artifacts
        assert pipe.stage is PipelineStage.RECONCILED
        assert isinstance(pipe.priced_lv, PricedLV)
        assert len(pipe.priced_lv.positions) == len(pipe.tender.positions) == 6
        assert pipe.unpriced_ids == []
        assert pipe.preisspiegel.coverage == 1.0

        # T07: the REAL rulebook computes the report and lets the gate pass
        report = pipe.run_compliance_gate()
        assert isinstance(report, ComplianceReport)
        assert report.export_blocked is False
        assert report.summary() == {"KO": 0, "WARNING": 0, "INFO": 0}
        # every non-R8 rule evaluated: preisspiegel + quotes are both present
        assert set(report.rules_run) == set(RULE_CODES) - {R8}
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED

        # human-in-the-loop before export
        pipe.confirm_human("hans@certus.example.com")
        assert pipe.priced_lv.is_approved
        assert pipe.priced_lv.approved_by == "hans@certus.example.com"
        assert pipe.priced_lv.approved_at is not None
        assert pipe.stage is PipelineStage.HUMAN_CONFIRMED

        # T09 with T08 verification inside: file written, stage EXPORTED
        out = tmp_path / "priced.onlv"
        xml = pipe.export(source=out)
        assert pipe.stage is PipelineStage.EXPORTED
        assert pipe.export_violations == []
        assert pipe.export_report is not None
        assert pipe.export_report.passed is True
        assert out.exists()
        assert out.read_text(encoding="utf-8") == xml

        # the exported .ONLV round-trips cleanly (T01 re-parse + T08 predicate)
        assert xml.startswith("<?xml")
        reparsed = parse_onlv(xml, source_document_id=pipe.tender.source_document_id).tender
        assert reparsed.position_numbers == pipe.tender.position_numbers
        assert verify_export(xml, pipe.tender, pipe.priced_lv) == []

    def test_export_refused_before_human_confirmation(self, tmp_path, monkeypatch):
        pipe = make_real_pipeline(tmp_path)
        drive_to_reconciled(pipe)
        pipe.run_compliance_gate()
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED

        calls = {"n": 0}
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: (
                calls.__setitem__("n", calls["n"] + 1),
                "",
            )[1],
        )
        with pytest.raises(HumanConfirmationRequiredError):
            pipe.export()
        assert calls["n"] == 0, "the T09 exporter must never run without human confirmation"
        assert pipe.export_xml is None
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED


# ---------------------------------------------------------------------------
# KO path: an unpriced mandatory position HALTS the pipeline (real rulebook)
# ---------------------------------------------------------------------------


class TestKoPath:
    def test_unpriced_mandatory_position_halts_and_surfaces_r1(self, tmp_path, monkeypatch):
        pipe = make_real_pipeline(tmp_path, model_call=partial_quote_model_call)
        drive_to_reconciled(pipe, KO_ONLV, source_document_id="doc_onlv_ko_001")

        # T06 leaves exactly the unquoted Grundposition unpriced
        assert pipe.unpriced_ids == [KO_UNPRICED_POSITION]
        assert [p.position_number for p in pipe.priced_lv.positions] == ["01.01.03.01.01"]

        # T07: the REAL rulebook computes a blocked report
        report = pipe.run_compliance_gate()
        assert pipe.stage is PipelineStage.HALTED
        assert report.export_blocked is True
        ko = report.ko_violations
        assert [v.code for v in ko] == [R1]
        assert [v.code for v in ko] == ["COMPLETENESS_UNPRICED_MANDATORY"]
        assert ko[0].position_number == KO_UNPRICED_POSITION
        assert ko[0].severity is Severity.KO
        assert ko[0].domain is RuleDomain.COMPLETENESS
        assert "01.01.03.01.02" in ko[0].message

        # HALTED is terminal: no confirmation, no export, no exporter call
        with pytest.raises(PipelineStateError):
            pipe.confirm_human("hans@certus.example.com")
        calls = {"n": 0}
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: (
                calls.__setitem__("n", calls["n"] + 1),
                "",
            )[1],
        )
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert calls["n"] == 0, "the T09 exporter must never run on a blocked report"
        assert pipe.export_xml is None


# ---------------------------------------------------------------------------
# Audit trail: one LedgerEntry per pipeline stage
# ---------------------------------------------------------------------------


class TestAuditTrail:
    def test_clean_path_appends_entry_per_stage(self, tmp_path):
        pipe = make_real_pipeline(tmp_path)
        drive_to_reconciled(pipe)
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        pipe.export()

        entries = read_entries(tmp_path / "ledger.jsonl")
        assert len(entries) == 9
        assert [e.event for e in entries] == [
            Event.PROGRESS,  # T01 ingest
            Event.PROGRESS,  # T02 package
            Event.PROGRESS,  # T03 match
            Event.PROGRESS,  # T04 dispatch
            Event.PROGRESS,  # T05 replies
            Event.PROGRESS,  # T06 reconcile
            Event.PROGRESS,  # T07 gate passed
            Event.REVIEW_PASSED,  # human confirmation
            Event.DECISION,  # T09 export (T08 verification inside)
        ]
        for entry in entries:
            assert entry.task_id == "T10"
            assert entry.summary
            assert entry.citations, "every step must carry a citation"

    def test_ko_path_records_halted_gate_decision(self, tmp_path):
        pipe = make_real_pipeline(tmp_path, model_call=partial_quote_model_call)
        drive_to_reconciled(pipe, KO_ONLV, source_document_id="doc_onlv_ko_001")
        pipe.run_compliance_gate()

        entries = read_entries(tmp_path / "ledger.jsonl")
        assert len(entries) == 7
        last = entries[-1]
        assert last.event is Event.DECISION
        assert "HALTED" in last.summary
        assert "KO" in last.summary
        assert all(e.task_id == "T10" for e in entries)
