"""Task graph and audit ledger contracts.

FROZEN.

``tasks/dag.yaml`` deserialises into ``TaskGraph``/``TaskNode``.
``tasks/ledger.jsonl`` is an append-only JSONL stream of ``LedgerEntry``.

Append-only means append-only: no worker edits or deletes a prior line.
"""

from __future__ import annotations

import json
from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import Field, model_validator

from .base import CertusModel, Confidence, new_id, utc_now


class Role(str, Enum):
    """Who is acting."""

    ARCHITECT = "architect"
    """Owns spec/ and tasks/. The only role allowed to change contracts."""

    WORKER = "worker"
    """Implements exactly one task inside its declared file_scope."""

    REVIEWER = "reviewer"
    """Verifies acceptance criteria; cannot write feature code."""

    INTEGRATOR = "integrator"
    """Wires tasks together and runs the end-to-end skeleton."""

    HUMAN = "human"
    """The GC estimator. Final authority on every price and every export."""


class Status(str, Enum):
    """Task lifecycle state."""

    PENDING = "pending"
    """Dependencies not yet satisfied."""

    READY = "ready"
    """Dependencies satisfied; claimable."""

    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    IN_REVIEW = "in_review"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


#: States from which no further work is expected.
TERMINAL_STATUSES: frozenset[Status] = frozenset(
    {Status.COMPLETED, Status.FAILED, Status.CANCELLED}
)


class Event(str, Enum):
    """What happened. One LedgerEntry records exactly one event."""

    STARTED = "started"
    PROGRESS = "progress"
    DECISION = "decision"
    BLOCKED = "blocked"
    HANDOFF = "handoff"
    REVIEW_REQUESTED = "review_requested"
    REVIEW_PASSED = "review_passed"
    REVIEW_FAILED = "review_failed"
    COMPLETED = "completed"
    FAILED = "failed"
    ESCALATED = "escalated"
    """Needs a human decision."""

    HUMAN_OVERRIDE = "human_override"
    """A human changed a machine decision. Always logged, never silent."""


class ModelTier(str, Enum):
    """Cost/capability tier a task should be run at."""

    LIGHT = "light"
    """Deterministic, mechanical work. Cheap model or plain code."""

    STANDARD = "standard"
    """Normal implementation work."""

    HEAVY = "heavy"
    """Ambiguous parsing, domain reasoning, architecture."""


# --------------------------------------------------------------------------
# Task graph
# --------------------------------------------------------------------------


class TaskNode(CertusModel):
    """One node of ``tasks/dag.yaml``."""

    id: str = Field(..., pattern=r"^T\d{2}$", description="Task id, e.g. T03")
    title: str = Field(..., min_length=1, max_length=200)
    description: str | None = Field(None, max_length=8000)
    role: Role = Role.WORKER
    status: Status = Status.PENDING
    model_tier: ModelTier = ModelTier.STANDARD

    depends_on: list[str] = Field(default_factory=list)
    file_scope: list[str] = Field(
        default_factory=list,
        description="Glob paths this task MAY write. Anything else is out of bounds.",
    )
    reads: list[str] = Field(
        default_factory=list, description="Paths the task may read but must not modify"
    )
    acceptance_criteria: list[str] = Field(default_factory=list, min_length=1)
    contracts: list[str] = Field(
        default_factory=list, description="Contract types this task imports"
    )
    produces: list[str] = Field(
        default_factory=list, description="Artifacts/types this task must emit"
    )
    owner: str | None = Field(None, description="agent_id that claimed the task")

    @model_validator(mode="after")
    def _no_self_dependency(self) -> TaskNode:
        if self.id in self.depends_on:
            raise ValueError(f"task {self.id} depends on itself")
        if len(set(self.depends_on)) != len(self.depends_on):
            raise ValueError(f"task {self.id} has duplicate dependencies")
        return self

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


class TaskGraph(CertusModel):
    """The whole DAG. Validates acyclicity and dependency existence."""

    version: str = "v0-contracts"
    project: str = "certus"
    tasks: list[TaskNode] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_dag(self) -> TaskGraph:
        ids = [t.id for t in self.tasks]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate task ids in the graph")
        known = set(ids)
        for task in self.tasks:
            for dep in task.depends_on:
                if dep not in known:
                    raise ValueError(f"task {task.id} depends on unknown task {dep}")

        # Kahn's algorithm - cycle detection.
        indegree = {t.id: len(t.depends_on) for t in self.tasks}
        dependents: dict[str, list[str]] = {t.id: [] for t in self.tasks}
        for task in self.tasks:
            for dep in task.depends_on:
                dependents[dep].append(task.id)
        queue = [tid for tid, deg in indegree.items() if deg == 0]
        visited = 0
        while queue:
            current = queue.pop()
            visited += 1
            for child in dependents[current]:
                indegree[child] -= 1
                if indegree[child] == 0:
                    queue.append(child)
        if visited != len(self.tasks):
            raise ValueError("task graph contains a cycle")
        return self

    def get(self, task_id: str) -> TaskNode | None:
        for task in self.tasks:
            if task.id == task_id:
                return task
        return None

    def ready(self) -> list[TaskNode]:
        """Tasks whose dependencies are all COMPLETED."""
        done = {t.id for t in self.tasks if t.status is Status.COMPLETED}
        return [
            t
            for t in self.tasks
            if t.status in {Status.PENDING, Status.READY}
            and set(t.depends_on) <= done
        ]


# --------------------------------------------------------------------------
# Ledger
# --------------------------------------------------------------------------


class LedgerEntry(CertusModel):
    """One append-only line of ``tasks/ledger.jsonl``.

    This is the audit log the human reviewer and any future auditor reads.
    Every agent writes at least one entry per task: ``started`` and a terminal
    ``completed``/``failed``.
    """

    id: str = Field(default_factory=lambda: new_id("led"))
    ts: datetime = Field(default_factory=utc_now)
    task_id: str = Field(..., min_length=1, description="TaskNode.id, e.g. T04")
    agent_id: str = Field(..., min_length=1, description="Stable identifier of the actor")
    model: str = Field(..., min_length=1, description="Model identifier, or 'human'")
    role: Role
    event: Event
    summary: str = Field(..., min_length=1, max_length=8000)

    #: Owning org (reliability 2026-12-20): the JSONL stream is a single
    #: GLOBAL file shared by every org's pipelines. Without an org stamp the
    #: audit mirror could not tell which org a line belongs to and attributed
    #: EVERY fresh line to whichever org happened to trigger the mirror —
    #: cross-tenant audit contamination (org B's /ledger showed org A's
    #: tender data). Older lines written before the stamp have ``None`` and
    #: are deliberately NOT mirrored (their attribution is unknowable).
    org_id: str | None = Field(
        None, description="Owning org id; None on entries written before stamping existed"
    )

    decisions: list[str] = Field(
        default_factory=list, description="Choices made and why - the reasoning record"
    )
    artifacts: list[str] = Field(
        default_factory=list, description="Paths/IDs of what was produced"
    )
    errors: list[str] = Field(default_factory=list)
    next_actions: list[str] = Field(
        default_factory=list, description="Explicit instructions to the next agent(s)"
    )
    confidence: Confidence = Field(
        1.0, description="Actor confidence that the work is correct"
    )
    citations: list[str] = Field(
        default_factory=list,
        description="Source refs backing the entry: 'path:line', a URL, or an OENORM clause",
    )

    duration_ms: int | None = Field(None, ge=0)
    parent_entry_id: str | None = Field(
        None, description="Prior entry this one continues"
    )

    @model_validator(mode="after")
    def _check_entry(self) -> LedgerEntry:
        if self.event is Event.FAILED and not self.errors:
            raise ValueError("a failed entry must record at least one error")
        if self.event is Event.BLOCKED and not self.next_actions:
            raise ValueError("a blocked entry must state what would unblock it")
        return self

    def to_jsonl(self) -> str:
        """One line, no trailing newline. Append with '\\n'."""
        return self.model_dump_json(exclude_none=False)

    @classmethod
    def from_jsonl(cls, line: str) -> LedgerEntry:
        return cls.model_validate(json.loads(line))


def append_entry(path: Any, entry: LedgerEntry) -> None:
    """Append one entry to a JSONL ledger. The ONLY sanctioned write path.

    Deliberately trivial and dependency-free: the audit log must never fail
    because of an abstraction.
    """
    with open(path, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(entry.to_jsonl() + "\n")


def read_entries(path: Any) -> list[LedgerEntry]:
    """Read a JSONL ledger. Blank lines are ignored."""
    entries: list[LedgerEntry] = []
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                entries.append(LedgerEntry.from_jsonl(line))
    return entries


__all__ = [
    "TERMINAL_STATUSES",
    "Event",
    "LedgerEntry",
    "ModelTier",
    "Role",
    "Status",
    "TaskGraph",
    "TaskNode",
    "append_entry",
    "read_entries",
]
