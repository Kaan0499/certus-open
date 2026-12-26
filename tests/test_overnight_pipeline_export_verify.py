"""Overnight-testing Task 3: cover the T08 export-time verification failure.

core/orchestration/pipeline.py ``export()`` lines ~619-628 (the HALT when
round-trip verification fails) were uncovered by the baseline suite. The
guarantee under test: a failed export verification HALTS the pipeline,
never records EXPORTED, never hands out the file, and surfaces the
violations for the human-review layer.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from core.orchestration import Pipeline, PipelineStage, ReplyInput
from core.orchestration.errors import ExportBlockedError, PipelineStateError
from spec.contracts.compliance import RuleDomain, Severity, Violation
from spec.contracts.supplier import Supplier, SupplierSource

ROOT = Path(__file__).resolve().parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"
REPLY_TEXT = (ROOT / "tests/fixtures/replies/reply_pdf_dump.txt").read_text(encoding="utf-8")
PDF_SRC = "src_pdf_reply_0001"


# ---------------------------------------------------------------------------
# Recorded model + fakes (mirror tests/test_t10_orchestrator.py)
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
    token = re.search(r"token: (\S+)", user).group(1)
    disclosed = {p.lstrip("Z") for p in re.findall(r"POS (Z?\d[\d.]*?) \|", user)}
    lines = [line for line in TEMPLATE_LINES if line["position_number"].lstrip("Z") in disclosed]
    return json.dumps(
        {
            "schema_version": "1.0",
            "token": token,
            "source_document_id": PDF_SRC,
            "source_format": "pdf",
            "quote": {
                "status": "received",
                "valid_until": "2027-09-30T00:00:00Z",
                "currency": "EUR",
                "nachlass_percent": None,
                "stated_total": None,
                "conditions": ["Angebot gueltig bis 30.09.2027"],
                "decline_reason": None,
            },
            "lines": lines,
            "unmapped": [],
        },
        ensure_ascii=False,
    )


def _suppliers(pipe: Pipeline) -> list[Supplier]:
    trades = sorted({p.trade for p in pipe.package_set.packages})
    return [
        Supplier(
            name="Belgor Bau GmbH",
            source=SupplierSource.UPLOADED_LIST,
            email="angebote@belgor-bau.example.com",
            trades=trades,
        )
    ]


def run_to_confirmed(tmp_path) -> Pipeline:
    """T01..T07 + human confirmation against the REAL rulebook."""
    from domains.construction.compliance import run_rulebook

    pipe = Pipeline(
        pipeline_id="pipe_overnight_t08",
        ledger_path=tmp_path / "ledger.jsonl",
        rulebook_call=run_rulebook,
        model_call=prompt_driven_model_call,
    )
    pipe.ingest(ONLV, source_document_id="doc_onlv_001")
    pipe.package()
    suppliers = _suppliers(pipe)
    pipe.match(suppliers)
    pipe.dispatch(suppliers)
    replies = [ReplyInput(request_id=r.request_id, text_export=REPLY_TEXT) for r in pipe.requests]
    pipe.ingest_replies(replies)
    pipe.reconcile()
    report = pipe.run_compliance_gate()
    assert not report.export_blocked, "fixture must pass the real gate"
    pipe.confirm_human("hans@certus.example.com")
    return pipe


def _ko_violation(code: str = "ROUNDTRIP_PARSE") -> Violation:
    return Violation(
        code=code,
        severity=Severity.KO,
        domain=RuleDomain.ROUNDTRIP,
        message="overnight: round-trip mismatch or price drift (test fixture)",
        position_number="01.01.03.01.01",
    )


class TestExportVerificationFailurePath:
    def test_verification_ko_halts_and_never_records_exported(self, tmp_path, monkeypatch):
        pipe = run_to_confirmed(tmp_path)

        def broken_verify(xml, tender, priced_lv):
            return [_ko_violation()]

        monkeypatch.setattr("domains.construction.export_onlv.verify_export", broken_verify)

        with pytest.raises(ExportBlockedError):
            pipe.export()

        assert pipe.stage is PipelineStage.HALTED
        assert pipe.export_xml is None
        assert pipe.export_report is not None
        assert pipe.export_report.export_blocked is True
        assert [v.code for v in pipe.export_violations] == ["ROUNDTRIP_PARSE"]
        # a halted pipeline can never be pushed further
        with pytest.raises(PipelineStateError):
            pipe.confirm_human("hans@certus.example.com")
        with pytest.raises(ExportBlockedError):
            pipe.export()

    def test_happy_path_still_records_exported(self, tmp_path):
        pipe = run_to_confirmed(tmp_path)
        xml = pipe.export()
        assert xml.startswith("<?xml")
        assert pipe.stage is PipelineStage.EXPORTED
        assert pipe.export_xml is not None
        assert pipe.export_violations == []

    def test_export_to_source_writes_file_only_after_verification(self, tmp_path):
        pipe = run_to_confirmed(tmp_path)
        out = tmp_path / "out" / "export.onlv"
        xml = pipe.export(source=out)
        assert xml.startswith("<?xml")
        assert out.exists()
        assert out.read_text(encoding="utf-8") == xml

    def test_verification_failure_with_source_writes_no_file(self, tmp_path, monkeypatch):
        pipe = run_to_confirmed(tmp_path)

        def broken_verify(xml, tender, priced_lv):
            return [_ko_violation(code="ROUNDTRIP_PARSE")]

        monkeypatch.setattr("domains.construction.export_onlv.verify_export", broken_verify)
        out = tmp_path / "out" / "must_not_exist.onlv"
        with pytest.raises(ExportBlockedError):
            pipe.export(source=out)
        assert not out.exists(), "a failed verification must never write the file"
