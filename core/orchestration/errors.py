"""T10: Orchestrator pipeline errors (typed, one per failure mode)."""

from __future__ import annotations


class T10Error(Exception):
    """Base class for all orchestrator (T10) errors."""


class PipelineStateError(T10Error):
    """A pipeline step was invoked out of order (illegal state transition)."""


class ComplianceRulebookUnavailableError(T10Error):
    """The T07 rulebook is not importable yet.

    T10 codes against the documented interface in
    ``domains/construction/compliance/DESIGN.md`` §2::

        run_rulebook(plv, *, tender, unpriced_ids=None,
                     preisspiegel=None, quotes=None) -> ComplianceReport

    If ``domains.construction.compliance.run_rulebook`` is not available at
    gate time, the gate cannot run and
    the pipeline must not export.
    """


class ComplianceGateNotRunError(T10Error):
    """Export was attempted before the compliance gate ran."""


class ExportBlockedError(T10Error):
    """The compliance report is export_blocked (any KO violation).

    The T09 exporter must never be called in this state.
    """


class HumanConfirmationRequiredError(T10Error):
    """Export was attempted without explicit human confirmation.

    The orchestrator never exports autonomously; a human reviewer must confirm
    first (liability safeguard, PRD 4.13/4.14).
    """


class ReplyNotDispatchedError(T10Error):
    """A reply references a request that was never dispatched."""


class PipelineNotRunError(T10Error):
    """A resource was requested before the pipeline reached the needed stage."""
