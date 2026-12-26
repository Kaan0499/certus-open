"""T10: End-to-end pipeline orchestrator.

Public API::

    from core.orchestration import Pipeline, PipelineStage, ReplyInput
    from core.orchestration.errors import (
        T10Error, PipelineStateError, ComplianceGateNotRunError,
        ComplianceRulebookUnavailableError, ExportBlockedError,
        HumanConfirmationRequiredError, ReplyNotDispatchedError,
    )

``Pipeline`` drives the full PRD sentence (T01 -> T02 -> T03 -> T04 -> T05 ->
T06 -> T07 compliance gate -> human confirmation -> T09 export). The T07
rulebook and the T05 model_call are injectable; the gate is mandatory and the
pipeline never exports autonomously. Every step appends a LedgerEntry.
"""

from .errors import (
    ComplianceGateNotRunError,
    ComplianceRulebookUnavailableError,
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineNotRunError,
    PipelineStateError,
    ReplyNotDispatchedError,
    T10Error,
)
from .pipeline import Pipeline, PipelineStage, PositionOverride, ReplyInput

__all__ = [
    "ComplianceGateNotRunError",
    "ComplianceRulebookUnavailableError",
    "ExportBlockedError",
    "HumanConfirmationRequiredError",
    "Pipeline",
    "PipelineNotRunError",
    "PipelineStage",
    "PipelineStateError",
    "PositionOverride",
    "ReplyInput",
    "ReplyNotDispatchedError",
    "T10Error",
]
