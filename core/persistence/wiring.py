"""Thin persistence wiring for the orchestrator (additive, no restructure).

The orchestrator ``Pipeline`` (core/orchestration) is NOT modified. Instead
this module provides:

- ``PersistentPipeline``: a ``Pipeline`` subclass that records every stage
  transition and can persist it (state snapshot + audit_log entry) when the
  caller explicitly ``await``s ``persist()``. There is deliberately NO
  fire-and-forget background task: a DB write only happens when awaited, so
  a crash or loop close can never silently drop a transition.
- ``persist_pipeline_snapshot``: a single-call helper for the API layer.

The pipeline's audit path (``_append``) is mirrored into the DB audit_log by
the same audit store, keeping the JSONL ledger and the queryable audit_log in
sync.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from core.orchestration import Pipeline, PipelineStage
from core.persistence.audit_store import append_audit_entry
from core.persistence.pipeline_store import save_pipeline_state
from db.models import PipelineRun
from spec.contracts.ledger import Event, LedgerEntry, Role


@dataclass
class PersistenceContext:
    """Everything the persistence hooks need to write one transition."""

    session: AsyncSession
    org_id: uuid.UUID
    tender_id: uuid.UUID
    audit_org_id: uuid.UUID


class PersistentPipeline(Pipeline):
    """A Pipeline that records transitions and persists them on ``persist()``.

    Usage (async driver):

        pipe = PersistentPipeline(pipeline_id=..., ledger_path=...)
        pipe.ingest(...)
        await pipe.persist(ctx)   # writes state_data + audit entry

    ``_transition`` only records the stage; nothing touches the DB until the
    caller awaits ``persist()``. Without a call to ``persist()`` the subclass
    behaves exactly like ``Pipeline`` (no side effects).
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        # Forwarding constructor: mirrors the dataclass ``Pipeline.__init__``
        # signature exactly (every arg is accepted and passed through verbatim).
        super().__init__(*args, **kwargs)
        self._pending_transitions: list[PipelineStage] = []

    def _transition(self, to: PipelineStage) -> None:
        super()._transition(to)
        self._pending_transitions.append(to)

    async def persist(self, ctx: PersistenceContext) -> None:
        """Persist every recorded transition: state snapshot + audit entry.

        Idempotent: recorded transitions are drained after the write, so a
        second ``persist()`` without new transitions is a no-op.
        """
        pending = list(self._pending_transitions)
        if not pending:
            return
        # One state snapshot captures the final stage; audit entries are
        # appended per recorded transition (the durable trail).
        await save_pipeline_state(
            ctx.session,
            org_id=ctx.org_id,
            pipeline=self,
            tender_id=ctx.tender_id,
        )
        for stage in pending:
            await append_audit_entry(
                ctx.session,
                org_id=ctx.audit_org_id,
                entry=LedgerEntry(
                    task_id="T10",
                    agent_id=self.agent_id,
                    model=self.model,
                    role=Role.WORKER,
                    event=Event.PROGRESS,
                    summary=f"pipeline transition -> {stage.value} (persisted)",
                    decisions=[f"stage {stage.value} persisted to pipelines.state_data"],
                    artifacts=[f"pipeline {self.pipeline_id}"],
                ),
            )
        await ctx.session.commit()
        # Drain only after a successful commit: if commit raises, the pending
        # transitions stay recorded so a retry of persist() is not a no-op.
        self._pending_transitions.clear()


async def persist_pipeline_snapshot(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    tender_id: uuid.UUID,
    pipeline: Pipeline,
) -> PipelineRun:
    """Single-call save of a pipeline state (used by the API layer).

    Returns the upserted ``PipelineRun`` row so callers can read its id.
    """
    return await save_pipeline_state(session, org_id=org_id, pipeline=pipeline, tender_id=tender_id)


__all__ = [
    "PersistenceContext",
    "PersistentPipeline",
    "persist_pipeline_snapshot",
]
