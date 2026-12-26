"""T10: End-to-end orchestrator tests.

Drives the full pipeline state machine (T01..T09) against the real domain
modules with a recorded, prompt-driven fake model (no ML runtime) and an
injected fake rulebook for the T07 gate. The gate is the liability line: on a
KO the pipeline HALTS and the T09 exporter is never called; export requires
explicit human confirmation; every step appends a LedgerEntry.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from core.orchestration.errors import (
    ComplianceGateNotRunError,
    ComplianceRulebookUnavailableError,
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineStateError,
    ReplyNotDispatchedError,
)
from spec.contracts.compliance import ComplianceReport, RuleDomain, Severity, Violation
from spec.contracts.ledger import Event, read_entries
from spec.contracts.packaging import Trade
from spec.contracts.supplier import Supplier, SupplierSource

ROOT = Path(__file__).resolve().parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"
REPLY_TEXT = (ROOT / "tests/fixtures/replies/reply_pdf_dump.txt").read_text(encoding="utf-8")

PDF_SRC = "src_pdf_reply_0001"


# ---------------------------------------------------------------------------
# Recorded model proposal (mirrors the T05 pdf fixture proposal)
# ---------------------------------------------------------------------------


def _line(
    raw_line_id,
    source_text,
    position_number,
    unit_price,
    *,
    quantity=None,
    unit=None,
    line_total=None,
    confidence=0.95,
    page=None,
    clause=None,
    snippet=None,
    source_document_id=None,
):
    citation = None
    if page is not None or clause is not None:
        citation = {
            "source_document_id": source_document_id,
            "page": page,
            "clause": clause,
            "snippet": snippet if snippet is not None else source_text,
        }
    return {
        "raw_line_id": raw_line_id,
        "source_text": source_text,
        "position_number": position_number,
        "unit_price": unit_price,
        "quantity": quantity,
        "unit": unit,
        "line_total": line_total,
        "lead_time_days": None,
        "alternative": False,
        "confidence": confidence,
        "citation": citation,
        "notes": None,
    }


def _proposal(token, source_document_id, source_format, *, lines=None) -> dict:
    return {
        "schema_version": "1.0",
        "token": token,
        "source_document_id": source_document_id,
        "source_format": source_format,
        "quote": {
            "status": "received",
            "valid_until": "2027-09-30T00:00:00Z",
            "currency": "EUR",
            "nachlass_percent": None,
            "stated_total": None,
            "conditions": ["Angebot gueltig bis 30.09.2027"],
            "decline_reason": None,
        },
        "lines": lines or [],
        "unmapped": [],
    }


TEMPLATE_LINES = [
    _line(
        "p1-L8",
        "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,50      2.125,00",
        "01.01.03.01.01",
        "8.50",
        quantity="250.000",
        unit="m3",
        line_total="2125.00",
        confidence=0.98,
        page=1,
        clause="L8",
        source_document_id=PDF_SRC,
    ),
    _line(
        "p1-L9",
        "01.01.03.01.02  Sonderbodensondierung         10,000    m2   15,20     152,00",
        "01.01.03.01.02",
        "15.20",
        quantity="10.000",
        unit="m2",
        line_total="152.00",
        confidence=0.96,
        page=1,
        clause="L9",
        source_document_id=PDF_SRC,
    ),
    _line(
        "p1-L10",
        "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   185,00    8.417,50",
        "01.01.07.03.01",
        "185.00",
        quantity="45.500",
        unit="m3",
        line_total="8417.50",
        confidence=0.97,
        page=1,
        clause="L10",
        source_document_id=PDF_SRC,
    ),
    # Task B (orchestrator): auto-select now gates on confidence >= 0.75, so
    # this recorded proposal uses a full-confidence explicit-number match
    # (0.95) - a 0.72 would be flagged for human confirmation and the
    # walking-skeleton coverage assertion would fail. See T05 for the
    # description-only confidence cap.
    _line(
        "p1-L11",
        "01.01.07.03.02  Betonpumpenzuschlag           45,500    m3   12,50     568,75",
        "01.01.07.03.02",
        "12.50",
        quantity="45.500",
        unit="m3",
        line_total="568.75",
        confidence=0.95,
        page=1,
        clause="L11",
        source_document_id=PDF_SRC,
    ),
    _line(
        "p2-L2",
        "02.01.13.01.01  Pauschal fuer Gehwegpflaster   1,000     PA   3.500,00  3.500,00",
        "02.01.13.01.01",
        "3500.00",
        quantity="1.000",
        unit="PA",
        line_total="3500.00",
        confidence=0.95,
        page=2,
        clause="L2",
        source_document_id=PDF_SRC,
    ),
    _line(
        "p2-L3",
        "02.01.13.01.02  Spezialpflaster Naturstein     120,000   m2   42,00     5.040,00",
        "02.01.13.01.02",
        "42.00",
        quantity="120.000",
        unit="m2",
        line_total="5040.00",
        confidence=0.94,
        page=2,
        clause="L3",
        source_document_id=PDF_SRC,
    ),
]


def prompt_driven_model_call(system: str, user: str) -> str:
    """A deterministic fake LLM: reads the user prompt and returns the recorded
    proposal for exactly the disclosed positions (Z-prefix normalised)."""
    token = re.search(r"token: (\S+)", user).group(1)
    pos_numbers = re.findall(r"POS (Z?\d[\d.]*?) \|", user)
    disclosed = {p.lstrip("Z") for p in pos_numbers}
    lines = [line for line in TEMPLATE_LINES if line["position_number"].lstrip("Z") in disclosed]
    return json.dumps(_proposal(token, PDF_SRC, "pdf", lines=lines), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


def fake_rulebook_factory(passed: bool):
    """A fake T07 gate that records its call and passes or blocks."""

    def _run(
        plv,
        *,
        tender,
        unpriced_ids=None,
        preisspiegel=None,
        quotes=None,
        market="at",
    ):
        del market  # market-aware gates read it; the fake ignores it
        _run.calls += 1  # type: ignore[attr-defined]
        violations: list[Violation] = []
        if not passed:
            violations.append(
                Violation(
                    code="FAKE_KO_UNPRICED",
                    severity=Severity.KO,
                    domain=RuleDomain.COMPLETENESS,
                    message="fake gate: mandatory position unpriced",
                    position_number=unpriced_ids[0] if unpriced_ids else None,
                )
            )
        return ComplianceReport(
            tender_id=tender.tender_id,
            subject_id=plv.priced_lv_id,
            subject_type="PricedLV",
            validator_version="t07-fake",
            rules_run=["R1", "R2"],
            violations=violations,
        )

    _run.calls = 0  # type: ignore[attr-defined]
    return _run


def build_suppliers(pipeline: Pipeline) -> list[Supplier]:
    """One contactable supplier covering every package trade."""
    if pipeline.package_set is not None:
        trades = sorted({p.trade for p in pipeline.package_set.packages})
    else:
        trades = []
    return [
        Supplier(
            name="Belgor Bau GmbH",
            source=SupplierSource.UPLOADED_LIST,
            email="angebote@belgor-bau.example.com",
            trades=trades,
        )
    ]


def run_to_reconciled(pipeline: Pipeline) -> Pipeline:
    """Advance the pipeline through T01..T06 (no gate, no export)."""
    pipeline.ingest(ONLV, source_document_id="doc_onlv_001")
    pipeline.package()
    suppliers = build_suppliers(pipeline)
    pipeline.match(suppliers)
    pipeline.dispatch(suppliers)
    replies = [
        ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipeline.requests
    ]
    pipeline.ingest_replies(replies)
    pipeline.reconcile()
    return pipeline


def make_pipeline(tmp_path, *, passed=True, model_call=prompt_driven_model_call) -> Pipeline:
    return Pipeline(
        pipeline_id="pipe_t10_test",
        ledger_path=tmp_path / "ledger.jsonl",
        rulebook_call=fake_rulebook_factory(passed),
        model_call=model_call,
    )


# ---------------------------------------------------------------------------
# State machine
# ---------------------------------------------------------------------------


class TestStateMachine:
    def test_full_sequence_of_transitions(self, tmp_path):
        pipe = make_pipeline(tmp_path)
        assert pipe.stage is PipelineStage.CREATED

        pipe.ingest(ONLV, source_document_id="doc_onlv_001")
        assert pipe.stage is PipelineStage.INGESTED
        pipe.package()
        assert pipe.stage is PipelineStage.PACKAGED
        suppliers = build_suppliers(pipe)
        pipe.match(suppliers)
        assert pipe.stage is PipelineStage.MATCHED
        pipe.dispatch(suppliers)
        assert pipe.stage is PipelineStage.DISPATCHED
        pipe.ingest_replies(
            [ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipe.requests]
        )
        assert pipe.stage is PipelineStage.REPLIES_INGESTED
        pipe.reconcile()
        assert pipe.stage is PipelineStage.RECONCILED
        pipe.run_compliance_gate()
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED
        pipe.confirm_human("hans@certus.example.com")
        assert pipe.stage is PipelineStage.HUMAN_CONFIRMED
        pipe.export()
        assert pipe.stage is PipelineStage.EXPORTED

    def test_illegal_transitions_raise(self, tmp_path):
        pipe = make_pipeline(tmp_path)
        with pytest.raises(PipelineStateError):
            pipe.package()
        with pytest.raises(PipelineStateError):
            pipe.match(build_suppliers(pipe) or [])
        with pytest.raises(PipelineStateError):
            pipe.dispatch([])
        with pytest.raises(PipelineStateError):
            pipe.ingest_replies([])
        with pytest.raises(PipelineStateError):
            pipe.reconcile()
        with pytest.raises(PipelineStateError):
            pipe.run_compliance_gate()
        with pytest.raises(PipelineStateError):
            pipe.confirm_human("hans@certus.example.com")

    def test_second_ingest_rejected(self, tmp_path):
        pipe = make_pipeline(tmp_path)
        pipe.ingest(ONLV, source_document_id="doc_onlv_001")
        with pytest.raises(PipelineStateError):
            pipe.ingest(ONLV)

    def test_halted_is_terminal(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=False))
        report = pipe.run_compliance_gate()
        assert report.export_blocked is True
        assert pipe.stage is PipelineStage.HALTED
        with pytest.raises(PipelineStateError):
            pipe.confirm_human("hans@certus.example.com")
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert pipe.export_xml is None


# ---------------------------------------------------------------------------
# The compliance gate
# ---------------------------------------------------------------------------


class TestComplianceGate:
    def test_gate_halts_on_ko_and_exporter_never_called(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=False))
        calls = {"n": 0}

        def spy(tender, priced_lv=None, source=None):
            calls["n"] += 1
            return ""

        monkeypatch.setattr("domains.construction.export_onlv.export_onlv", spy)
        report = pipe.run_compliance_gate()
        assert pipe.stage is PipelineStage.HALTED
        assert report.export_blocked is True
        assert [v.code for v in report.ko_violations] == ["FAKE_KO_UNPRICED"]
        with pytest.raises(ExportBlockedError):
            pipe.export()
        assert calls["n"] == 0, "the T09 exporter must never run on a blocked report"

    def test_clean_gate_proceeds_and_runs_rulebook(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=True))
        rulebook = pipe.rulebook_call
        before = getattr(rulebook, "calls", 0)
        report = pipe.run_compliance_gate()
        assert report.passed is True
        assert pipe.stage is PipelineStage.COMPLIANCE_CHECKED
        assert getattr(rulebook, "calls", 0) == before + 1

    def test_export_without_gate_refused(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=True))
        calls = {"n": 0}
        monkeypatch.setattr(
            "domains.construction.export_onlv.export_onlv",
            lambda tender, priced_lv=None, source=None: (
                calls.__setitem__("n", calls["n"] + 1),
                "",
            )[1],
        )
        with pytest.raises(ComplianceGateNotRunError):
            pipe.export()
        assert calls["n"] == 0

    def test_default_rulebook_unavailable_until_t07_lands(self, tmp_path):
        try:
            from domains.construction.compliance import run_rulebook
        except (ImportError, AttributeError):
            run_rulebook = None  # type: ignore[assignment]
        if run_rulebook is not None:
            pytest.skip("T07 rulebook has landed; the unavailable path no longer applies")
        pipe = run_to_reconciled(
            Pipeline(
                pipeline_id="pipe_t10_test",
                ledger_path=tmp_path / "ledger.jsonl",
                model_call=prompt_driven_model_call,
            )
        )
        with pytest.raises(ComplianceRulebookUnavailableError):
            pipe.run_compliance_gate()
        with pytest.raises(ComplianceGateNotRunError):
            pipe.export()

    def test_real_rulebook_against_documented_interface(self, tmp_path):
        pytest.importorskip("domains.construction.compliance.rulebook")
        from domains.construction.compliance import run_rulebook

        pipe = run_to_reconciled(
            Pipeline(
                pipeline_id="pipe_t10_real",
                ledger_path=tmp_path / "ledger.jsonl",
                rulebook_call=run_rulebook,
                model_call=prompt_driven_model_call,
            )
        )
        report = pipe.run_compliance_gate()
        assert isinstance(report, ComplianceReport)
        assert report.rules_run, "rules_run must list every evaluated rule"
        assert report.export_blocked is False
        pipe.confirm_human("hans@certus.example.com")
        xml = pipe.export()
        assert xml.startswith("<?xml")


# ---------------------------------------------------------------------------
# Human in the loop
# ---------------------------------------------------------------------------


class TestHumanInTheLoop:
    def test_export_requires_explicit_human_confirmation(self, tmp_path, monkeypatch):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=True))
        pipe.run_compliance_gate()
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
        assert calls["n"] == 0, "never export autonomously"

    def test_confirmation_records_reviewer_and_unlocks_export(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=True))
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        assert pipe.priced_lv.is_approved
        assert pipe.priced_lv.approved_by == "hans@certus.example.com"
        assert pipe.priced_lv.approved_at is not None
        assert pipe.stage is PipelineStage.HUMAN_CONFIRMED
        xml = pipe.export()
        assert xml.startswith("<?xml")
        assert pipe.stage is PipelineStage.EXPORTED


# ---------------------------------------------------------------------------
# Audit trail
# ---------------------------------------------------------------------------


class TestAuditTrail:
    def test_every_step_appends_a_ledger_entry(self, tmp_path):
        ledger = tmp_path / "ledger.jsonl"
        pipe = Pipeline(
            pipeline_id="pipe_t10_audit",
            ledger_path=ledger,
            rulebook_call=fake_rulebook_factory(True),
            model_call=prompt_driven_model_call,
        )
        pipe.ingest(ONLV, source_document_id="doc_onlv_001")
        pipe.package()
        suppliers = build_suppliers(pipe)
        pipe.match(suppliers)
        pipe.dispatch(suppliers)
        pipe.ingest_replies(
            [ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipe.requests]
        )
        pipe.reconcile()
        pipe.run_compliance_gate()
        pipe.confirm_human("hans@certus.example.com")
        pipe.export()

        entries = read_entries(ledger)
        assert len(entries) == 9
        events = [e.event for e in entries]
        assert events == [
            Event.PROGRESS,  # T01 ingest
            Event.PROGRESS,  # T02 package
            Event.PROGRESS,  # T03 match
            Event.PROGRESS,  # T04 dispatch
            Event.PROGRESS,  # T05 replies
            Event.PROGRESS,  # T06 reconcile
            Event.PROGRESS,  # T07 gate passed
            Event.REVIEW_PASSED,  # human confirmation
            Event.DECISION,  # T09 export
        ]
        for entry in entries:
            assert entry.task_id == "T10"
            assert entry.summary
            assert entry.citations, "every step must carry a citation"

    def test_blocked_gate_records_decision(self, tmp_path):
        ledger = tmp_path / "ledger.jsonl"
        pipe = Pipeline(
            pipeline_id="pipe_t10_audit",
            ledger_path=ledger,
            rulebook_call=fake_rulebook_factory(False),
            model_call=prompt_driven_model_call,
        )
        run_to_reconciled(pipe)
        pipe.run_compliance_gate()
        entries = read_entries(ledger)
        last = entries[-1]
        assert last.event is Event.DECISION
        assert "HALTED" in last.summary
        assert "KO" in last.summary


# ---------------------------------------------------------------------------
# T05 reply wiring
# ---------------------------------------------------------------------------


class TestReplyWiring:
    def test_replies_ground_every_disclosed_position(self, tmp_path):
        pipe = run_to_reconciled(make_pipeline(tmp_path, passed=True))
        assert len(pipe.quotes) == len(pipe.requests)
        grounded = [line for q in pipe.quotes for line in q.grounded_lines]
        assert {line.position_number for line in grounded} == set(pipe.tender.position_numbers)
        assert len(pipe.priced_lv.positions) == len(pipe.tender.positions)
        assert pipe.unpriced_ids == []
        assert pipe.preisspiegel.coverage == 1.0
        # every priced position traces to a supplier quote with a citation
        for pos in pipe.priced_lv.positions:
            assert pos.source_quote_id is not None
            assert pos.citation is not None

    def test_unknown_reply_request_rejected(self, tmp_path):
        pipe = make_pipeline(tmp_path)
        pipe.ingest(ONLV, source_document_id="doc_onlv_001")
        pipe.package()
        suppliers = build_suppliers(pipe)
        pipe.match(suppliers)
        pipe.dispatch(suppliers)
        with pytest.raises(ReplyNotDispatchedError):
            pipe.ingest_replies(
                [ReplyInput(request_id="req_not_dispatched", text_export=REPLY_TEXT)]
            )


# ---------------------------------------------------------------------------
# FastAPI surface
# ---------------------------------------------------------------------------


class TestApi:
    def _app(self, make_app, *, passed=True):
        return make_app(passed=passed).app

    def _upload(self, client, path=ONLV) -> dict:
        return client.post(
            "/api/v1/tenders/upload",
            json={"xml": path.read_text(encoding="utf-8"), "source_document_id": "doc_onlv_001"},
        )

    def _suppliers_json(self) -> list[dict]:
        # One supplier carrying every Gewerke covers any package; trade
        # matching itself is T03's own suite, this is pure pipeline wiring.
        return [
            {
                "name": "Belgor Bau GmbH",
                "source": "uploaded_list",
                "email": "angebote@belgor-bau.example.com",
                "trades": [t.value for t in Trade],
            }
        ]

    def test_upload_ingests_tender(self, make_app):
        client = TestClient(self._app(make_app))
        resp = self._upload(client)
        assert resp.status_code == 200
        body = resp.json()
        assert body["pipeline_id"].startswith("pipe_")
        assert body["stage"] == "ingested"
        assert len(body["tender"]["positions"]) == 6

    def test_run_approve_export_walking_skeleton(self, make_app):
        client = TestClient(self._app(make_app))
        upload = self._upload(client)
        pipe_id = upload.json()["pipeline_id"]
        suppliers = self._suppliers_json()

        # Phase 1: package -> match -> dispatch (replies reference these ids)
        r1 = client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": suppliers, "replies": []}
        )
        assert r1.status_code == 200
        assert r1.json()["stage"] == "dispatched"
        request_ids = r1.json()["request_ids"]
        assert len(request_ids) == 3  # ERDBAU, BETON, AUSSENANLAGEN (real LB-HB 03/07/13)

        # Phase 2: replies -> reconcile -> gate
        replies = [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids]
        r2 = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": suppliers, "replies": replies},
        )
        assert r2.status_code == 200
        status2 = r2.json()
        assert status2["stage"] == "compliance_checked"
        assert status2["export_blocked"] is False
        assert status2["export_ready"] is False

        # PricedLV + report are exposed to the review layer
        plv = client.get(f"/api/v1/pipelines/{pipe_id}/priced-lv")
        assert plv.status_code == 200
        assert len(plv.json()["priced_lv"]["positions"]) == 6
        report = client.get(f"/api/v1/pipelines/{pipe_id}/report")
        assert report.status_code == 200
        assert report.json()["rules_run"] == ["R1", "R2"]

        # Export is refused until a human confirms
        blocked = client.post(f"/api/v1/pipelines/{pipe_id}/export")
        assert blocked.status_code == 403

        approve = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve", json={"reviewer": "hans@certus.example.com"}
        )
        assert approve.status_code == 200
        assert approve.json()["export_ready"] is True

        exported = client.post(f"/api/v1/pipelines/{pipe_id}/export")
        assert exported.status_code == 200
        assert exported.text.startswith("<?xml")
        assert "<ONLV" in exported.text
        assert client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["stage"] == "exported"

    def test_gate_halt_blocks_export_endpoint(self, make_app):
        client = TestClient(self._app(make_app, passed=False))
        upload = self._upload(client)
        pipe_id = upload.json()["pipeline_id"]
        suppliers = self._suppliers_json()
        client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": suppliers, "replies": []}
        )
        request_ids = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["request_ids"]
        replies = [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids]
        run = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={"suppliers": suppliers, "replies": replies},
        )
        assert run.status_code == 200
        status = run.json()
        assert status["stage"] == "halted"
        assert status["halted"] is True
        assert "FAKE_KO_UNPRICED" in status["ko_violation_codes"]
        # approve cannot unlock a halted pipeline; export stays forbidden
        approve = client.post(
            f"/api/v1/pipelines/{pipe_id}/approve", json={"reviewer": "hans@certus.example.com"}
        )
        assert approve.status_code == 409
        assert client.post(f"/api/v1/pipelines/{pipe_id}/export").status_code == 403

    def test_export_without_approval_is_403(self, make_app):
        client = TestClient(self._app(make_app))
        upload = self._upload(client)
        pipe_id = upload.json()["pipeline_id"]
        suppliers = self._suppliers_json()
        client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": suppliers, "replies": []}
        )
        rids = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()["request_ids"]
        run = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={
                "suppliers": suppliers,
                "replies": [{"request_id": r, "text_export": REPLY_TEXT} for r in rids],
            },
        )
        assert run.json()["stage"] == "compliance_checked"
        assert client.post(f"/api/v1/pipelines/{pipe_id}/export").status_code == 403

    def test_unknown_pipeline_404(self, make_app):
        client = TestClient(self._app(make_app))
        assert client.get("/api/v1/pipelines/nope/status").status_code == 404
        assert client.post("/api/v1/pipelines/nope/export").status_code == 404

    def test_run_requires_suppliers(self, make_app):
        client = TestClient(self._app(make_app))
        pipe_id = self._upload(client).json()["pipeline_id"]
        resp = client.post(f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": []})
        assert resp.status_code == 422

    def test_run_rejects_unknown_request_reply(self, make_app):
        client = TestClient(self._app(make_app))
        upload = self._upload(client)
        pipe_id = upload.json()["pipeline_id"]
        suppliers = self._suppliers_json()
        client.post(
            f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": suppliers, "replies": []}
        )
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={
                "suppliers": suppliers,
                "replies": [{"request_id": "req_bogus", "text_export": REPLY_TEXT}],
            },
        )
        assert resp.status_code == 400
