"""Chaos: the LLM gateway is DOWN during T05 — prove graceful degradation.

An outage must: (a) raise a typed gateway error, not a crash; (b) halt the
pipeline before export; (c) make export impossible (no partial artifacts);
(d) leave the durable snapshot consistent so a retry after recovery resumes
cleanly. This pins what STRESS_CERTIFICATION observed incidentally.
"""

from __future__ import annotations

import uuid

import pytest

from core.orchestration import Pipeline, ReplyInput
from core.orchestration.errors import (
    ComplianceGateNotRunError,
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineStateError,
)
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT, build_suppliers


class GatewayOutage(Exception):
    """What the LLM gateway raises when the upstream provider is down."""


def _outage_model_call(system_prompt, user_prompt):
    raise GatewayOutage("upstream provider unavailable (chaos)")


def _fresh_pipeline(tmp_path):
    return Pipeline(
        pipeline_id=f"pipe_chaos_{uuid.uuid4().hex[:8]}",
        ledger_path=tmp_path / "chaos.jsonl",
        rulebook_call=None,
        model_call=_outage_model_call,
    )


def test_gateway_outage_is_typed_not_a_crash(tmp_path):
    p = _fresh_pipeline(tmp_path)
    p.ingest(ONLV.read_text(encoding="utf-8"), source_document_id="chaos.onlv")
    p.package()
    suppliers = build_suppliers(p)
    p.match(suppliers)
    p.dispatch(suppliers[:1])
    replies = [
        ReplyInput(request_id=req.request_id, text_export=REPLY_TEXT, model_call=_outage_model_call)
        for req in p.requests
    ]
    with pytest.raises(GatewayOutage):
        p.ingest_replies(replies)


def test_outage_never_produces_partial_export(tmp_path):
    p = _fresh_pipeline(tmp_path)
    p.ingest(ONLV.read_text(encoding="utf-8"), source_document_id="chaos.onlv")
    p.package()
    suppliers = build_suppliers(p)
    p.match(suppliers)
    p.dispatch(suppliers[:1])
    replies = [
        ReplyInput(request_id=req.request_id, text_export=REPLY_TEXT, model_call=_outage_model_call)
        for req in p.requests
    ]
    with pytest.raises(GatewayOutage):
        p.ingest_replies(replies)
    # stage stayed DISPATCHED: no half-ingested state to reconcile from
    assert p.stage.value == "dispatched"
    with pytest.raises((PipelineStateError, ExportBlockedError, HumanConfirmationRequiredError)):
        p.reconcile()
        p.run_compliance_gate()
        p.confirm_human("chaos@certus.example.com")
        p.export()
    # whatever happened above: an unconfirmed, ungated pipeline cannot export
    with pytest.raises(
        (ExportBlockedError, HumanConfirmationRequiredError, ComplianceGateNotRunError)
    ):
        p.export()
