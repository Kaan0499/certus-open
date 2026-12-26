"""Pipeline store: load/save orchestrator PipelineState to/from the DB.

The orchestrator ``Pipeline`` (core/orchestration) stays in-memory and
untouched. This store snapshots its state into ``pipelines.state_data`` JSONB
(contract models dumped with ``model_dump(mode=\"json\")``) and reconstructs a
fresh ``Pipeline`` on load - a simulated restart round-trip.

Callables (rulebook_call / model_call) are never serialized; they are
re-injected by the caller (API layer) on load.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.orchestration import Pipeline, PipelineStage
from core.orchestration.errors import PipelineNotRunError
from db.models import PipelineRun
from db.models.enums import PipelineStage as DbPipelineStage
from spec.contracts.compliance import ComplianceReport, Violation
from spec.contracts.extraction import ExtractionResult
from spec.contracts.packaging import TradePackageSet
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import (
    PriceRequest,
    Supplier,
    SupplierMatch,
    SupplierQuote,
)
from spec.contracts.tender import StructuredTender

#: Contract models Pipeline stores, keyed by Pipeline attribute name.
_ARTIFACT_MODELS: dict[str, Any] = {
    "tender": StructuredTender,
    "package_set": TradePackageSet,
    "suppliers": Supplier,
    "requests": PriceRequest,
    "quotes": SupplierQuote,
    "extractions": ExtractionResult,
    "preisspiegel": Preisspiegel,
    "priced_lv": PricedLV,
    "report": ComplianceReport,
    "export_report": ComplianceReport,
}


def snapshot_state(pipeline: Pipeline) -> dict[str, Any]:
    """Serialize every persistable Pipeline artifact to JSON-ready dicts.

    ``outbox`` is intentionally NOT persisted: it is a transient dispatch
    envelope; ``requests`` carries the durable state. Callables are excluded.
    """
    state: dict[str, Any] = {
        "pipeline_id": pipeline.pipeline_id,
        "stage": pipeline.stage.value,
        "agent_id": pipeline.agent_id,
        "model": pipeline.model,
    }
    for attr in _ARTIFACT_MODELS:
        value = getattr(pipeline, attr, None)
        if value is None:
            state[attr] = None
        elif attr == "suppliers" or attr == "requests" or attr == "quotes" or attr == "extractions":
            state[attr] = [m.model_dump(mode="json") for m in value]
        else:
            state[attr] = value.model_dump(mode="json")
    # matches: list[list[SupplierMatch]]
    state["matches"] = [
        [m.model_dump(mode="json") for m in match_list] for match_list in pipeline.matches
    ]
    state["unpriced_ids"] = list(pipeline.unpriced_ids)
    state["export_xml"] = pipeline.export_xml
    state["export_violations"] = [v.model_dump(mode="json") for v in pipeline.export_violations]
    return state


def restore_state(state: dict[str, Any], pipeline: Pipeline) -> Pipeline:
    """Rehydrate a Pipeline from a snapshot (in place, returns it)."""
    pipeline.stage = PipelineStage(state["stage"])
    pipeline.agent_id = state.get("agent_id", pipeline.agent_id)
    pipeline.model = state.get("model", pipeline.model)

    for attr, model in _ARTIFACT_MODELS.items():
        raw = state.get(attr)
        if raw is None:
            setattr(pipeline, attr, None)
            continue
        if attr in {"suppliers", "requests", "quotes", "extractions"}:
            setattr(pipeline, attr, [model.model_validate(item) for item in raw])
        else:
            setattr(pipeline, attr, model.model_validate(raw))

    pipeline.matches = [
        [SupplierMatch.model_validate(m) for m in match_list]
        for match_list in state.get("matches", [])
    ]
    pipeline.unpriced_ids = list(state.get("unpriced_ids", []))
    pipeline.export_xml = state.get("export_xml")
    pipeline.export_violations = [
        Violation.model_validate(v) for v in state.get("export_violations", [])
    ]
    return pipeline


async def save_pipeline_state(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    pipeline: Pipeline,
    tender_id: uuid.UUID,
) -> PipelineRun:
    """Upsert the pipelines row with a fresh state snapshot."""
    stmt = select(PipelineRun).where(
        PipelineRun.org_id == org_id,
        PipelineRun.tender_id == tender_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    snapshot = snapshot_state(pipeline)
    if row is None:
        row = PipelineRun(
            org_id=org_id,
            tender_id=tender_id,
            stage=DbPipelineStage(pipeline.stage.value),
            state_data=snapshot,
        )
        session.add(row)
    else:
        row.stage = DbPipelineStage(pipeline.stage.value)
        row.state_data = snapshot
    await session.flush()
    return row


async def load_pipeline_state(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    pipeline_id: str,
    ledger_path: Path,
    rulebook_call: Any | None = None,
    model_call: Any | None = None,
) -> Pipeline:
    """Reconstruct a Pipeline from its persisted row (simulated restart)."""
    stmt = select(PipelineRun).where(
        PipelineRun.org_id == org_id,
        PipelineRun.state_data["pipeline_id"].as_string() == pipeline_id,
    )
    result = await session.execute(stmt)
    row = result.scalar_one_or_none()
    if row is None or not row.state_data:
        raise PipelineNotRunError(f"no persisted pipeline state for {pipeline_id!r} in this org")
    pipeline = Pipeline(
        pipeline_id=pipeline_id,
        ledger_path=ledger_path,
        rulebook_call=rulebook_call,
        model_call=model_call,
    )
    return restore_state(row.state_data, pipeline)


async def list_pipelines(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    limit: int = 100,
    offset: int = 0,
) -> list[PipelineRun]:
    stmt = (
        select(PipelineRun)
        .where(PipelineRun.org_id == org_id)
        .order_by(PipelineRun.updated_at.desc())
        .limit(limit)
        .offset(offset)
    )
    result = await session.execute(stmt)
    return list(result.scalars().all())


__all__ = [
    "list_pipelines",
    "load_pipeline_state",
    "restore_state",
    "save_pipeline_state",
    "snapshot_state",
]
