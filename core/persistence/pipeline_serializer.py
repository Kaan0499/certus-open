"""Serialize a ``Pipeline`` state machine to/from a plain JSON-friendly dict.

The frozen contract types under ``spec/contracts/`` are the source of truth:
every artifact round-trips through ``model_dump(mode="json")`` /
``model_validate`` so no contract rule is bypassed. Only pipeline state is
serialized; app-level adapters (``rulebook_call``, ``model_call``,
``audit_sink``) are re-injected by the caller on load.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from core.orchestration.pipeline import Pipeline, PipelineStage
from domains.construction.outreach.dispatcher import Outbox, OutboxEntry
from spec.contracts.compliance import ComplianceReport, Violation
from spec.contracts.extraction import ExtractionResult
from spec.contracts.ledger import LedgerEntry
from spec.contracts.packaging import TradePackageSet
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import (
    PriceRequest,
    RequestStatus,
    Supplier,
    SupplierMatch,
    SupplierQuote,
)
from spec.contracts.tender import StructuredTender

#: Sentinel path used when a pipeline is rebuilt from the DB and writes its
#: audit trail through ``audit_sink`` instead of a file.
_DEAD_LEDGER_PATH = Path("/dev/null")


def _dump(obj: Any) -> dict | None:
    return obj.model_dump(mode="json") if obj is not None else None


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt


def _outbox_to_dict(outbox: Outbox) -> list[dict]:
    return [
        {
            "request": entry.request.model_dump(mode="json"),
            "rendered_subject": entry.rendered_subject,
            "rendered_body": entry.rendered_body,
            "dispatched_at": entry.dispatched_at.isoformat()
            if entry.dispatched_at is not None
            else None,
            "status": entry.status.value,
            "reminder_count": entry.reminder_count,
            "next_reminder_at": entry.next_reminder_at.isoformat()
            if entry.next_reminder_at is not None
            else None,
        }
        for entry in outbox._entries.values()
    ]


def _outbox_from_dict(entries: list[dict]) -> Outbox:
    outbox = Outbox()
    for e in entries:
        outbox.add(
            OutboxEntry(
                request=PriceRequest.model_validate(e["request"]),
                rendered_subject=e["rendered_subject"],
                rendered_body=e["rendered_body"],
                dispatched_at=_parse_dt(e.get("dispatched_at")),
                status=RequestStatus(e.get("status", RequestStatus.DRAFT.value)),
                reminder_count=e.get("reminder_count", 0),
                next_reminder_at=_parse_dt(e.get("next_reminder_at")),
            )
        )
    return outbox


def pipeline_to_dict(pipeline: Pipeline) -> dict:
    """Flatten a Pipeline into a JSON-safe dict for the ``pipelines`` row."""
    return {
        "pipeline_id": pipeline.pipeline_id,
        "stage": pipeline.stage.value,
        "agent_id": pipeline.agent_id,
        "model": pipeline.model,
        "tender": _dump(pipeline.tender),
        "package_set": _dump(pipeline.package_set),
        "matches": [[m.model_dump(mode="json") for m in matches] for matches in pipeline.matches],
        "suppliers": [_dump(s) for s in pipeline.suppliers],
        "requests": [_dump(r) for r in pipeline.requests],
        "outbox": _outbox_to_dict(cast(Outbox, pipeline.outbox))
        if pipeline.outbox is not None
        else None,
        "extractions": [_dump(e) for e in pipeline.extractions],
        "quotes": [_dump(q) for q in pipeline.quotes],
        "preisspiegel": _dump(pipeline.preisspiegel),
        "priced_lv": _dump(pipeline.priced_lv),
        "unpriced_ids": list(pipeline.unpriced_ids),
        "report": _dump(pipeline.report),
        "export_xml": pipeline.export_xml,
        "export_report": _dump(pipeline.export_report),
        "export_violations": [_dump(v) for v in pipeline.export_violations],
    }


def pipeline_from_dict(
    data: dict,
    *,
    rulebook_call: Callable[..., object] | None = None,
    model_call: Callable[[str, str], str] | None = None,
    audit_sink: Callable[[LedgerEntry], None] | None = None,
) -> Pipeline:
    """Rebuild a Pipeline from a serialized dict (adapters are re-injected)."""
    pipeline = Pipeline(
        pipeline_id=data["pipeline_id"],
        ledger_path=_DEAD_LEDGER_PATH,
        rulebook_call=rulebook_call,
        model_call=model_call,
        audit_sink=audit_sink,
    )
    pipeline.stage = PipelineStage(data["stage"])
    pipeline.agent_id = data.get("agent_id", "forge")
    pipeline.model = data.get("model", "certus-pipeline-v0")

    tender = data.get("tender")
    pipeline.tender = StructuredTender.model_validate(tender) if tender else None
    package_set = data.get("package_set")
    pipeline.package_set = TradePackageSet.model_validate(package_set) if package_set else None
    pipeline.matches = [
        [SupplierMatch.model_validate(m) for m in matches] for matches in data.get("matches", [])
    ]
    pipeline.suppliers = [Supplier.model_validate(s) for s in data.get("suppliers", [])]
    pipeline.requests = [PriceRequest.model_validate(r) for r in data.get("requests", [])]
    outbox = data.get("outbox")
    pipeline.outbox = _outbox_from_dict(outbox) if outbox is not None else None
    pipeline.extractions = [ExtractionResult.model_validate(e) for e in data.get("extractions", [])]
    pipeline.quotes = [SupplierQuote.model_validate(q) for q in data.get("quotes", [])]
    preisspiegel = data.get("preisspiegel")
    pipeline.preisspiegel = Preisspiegel.model_validate(preisspiegel) if preisspiegel else None
    priced_lv = data.get("priced_lv")
    pipeline.priced_lv = PricedLV.model_validate(priced_lv) if priced_lv else None
    pipeline.unpriced_ids = list(data.get("unpriced_ids", []))
    report = data.get("report")
    pipeline.report = ComplianceReport.model_validate(report) if report else None
    pipeline.export_xml = data.get("export_xml")
    export_report = data.get("export_report")
    pipeline.export_report = (
        ComplianceReport.model_validate(export_report) if export_report else None
    )
    pipeline.export_violations = [
        Violation.model_validate(v) for v in data.get("export_violations", [])
    ]
    return pipeline
