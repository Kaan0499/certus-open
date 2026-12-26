"""Compliance contracts - schema and OENORM rule checking before export.

FROZEN. Output of T07, gate for T08.

The one rule that matters: **a single KO violation blocks export.**
``ComplianceReport.export_blocked`` is the only sanctioned way to ask.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import Field, model_validator

from .base import CertusModel, Citation, new_id, utc_now


class Severity(str, Enum):
    """Violation severity. Ordering matters: KO > WARNING > INFO."""

    KO = "KO"
    """Knock-out. Export is blocked. No override without an architect decision."""

    WARNING = "WARNING"
    """Human must look, but export may proceed after acknowledgement."""

    INFO = "INFO"
    """Informational only."""


#: Severities that block an export.
BLOCKING_SEVERITIES: frozenset[Severity] = frozenset({Severity.KO})


class RuleDomain(str, Enum):
    """Which rulebook a violation comes from."""

    SCHEMA = "schema"
    """.ONLV / OENORM A 2063 XML schema validity."""

    OENORM = "oenorm"
    """OENORM content rules (Kurztext length, quantity scale, Positionsart)."""

    COMPLETENESS = "completeness"
    """Unpriced positions, missing packages, gaps in the Preisspiegel."""

    ARITHMETIC = "arithmetic"
    """Sum/rounding mismatches."""

    PROVENANCE = "provenance"
    """Ungrounded values, missing citations, unapproved price origins."""

    ROUNDTRIP = "roundtrip"
    """Exported file does not re-parse to an equivalent structure."""

    COMMERCIAL = "commercial"
    """Outliers, implausible prices, expired Bindefrist."""


class Violation(CertusModel):
    """A single rule failure, pinned to a location and a rule reference."""

    violation_id: str = Field(default_factory=lambda: new_id("vio"))
    code: str = Field(
        ...,
        min_length=1,
        max_length=64,
        pattern=r"^[A-Z0-9_.]+$",
        description="Stable machine code, e.g. OENORM_KURZTEXT_TOO_LONG",
    )
    severity: Severity
    domain: RuleDomain = RuleDomain.OENORM
    message: str = Field(..., min_length=1, max_length=2000)

    position_number: Optional[str] = Field(
        None, description="LV position the violation applies to, if any"
    )
    field_path: Optional[str] = Field(
        None, description="Dotted path to the offending field, e.g. positions[3].kurztext"
    )
    rule_reference: Optional[str] = Field(
        None, description="Clause reference, e.g. 'OENORM A 2063:2021 5.2.3'"
    )
    observed: Optional[str] = Field(None, max_length=2000)
    expected: Optional[str] = Field(None, max_length=2000)
    remediation: Optional[str] = Field(
        None, max_length=2000, description="What a human should do about it"
    )
    citation: Optional[Citation] = None

    acknowledged_by: Optional[str] = Field(
        None, description="Human who accepted a WARNING; never valid for a KO"
    )

    @model_validator(mode="after")
    def _ko_cannot_be_waved(self) -> "Violation":
        if self.severity is Severity.KO and self.acknowledged_by:
            raise ValueError(
                "a KO violation cannot be acknowledged away; fix it or fail the export"
            )
        return self

    @property
    def is_blocking(self) -> bool:
        return self.severity in BLOCKING_SEVERITIES


class ComplianceReport(CertusModel):
    """The verdict on one artifact (a PricedLV, an export file, a tender)."""

    report_id: str = Field(default_factory=lambda: new_id("cmp"))
    tender_id: str = Field(..., min_length=1)
    subject_id: str = Field(
        ..., min_length=1, description="ID of the artifact that was checked"
    )
    subject_type: str = Field(
        ..., min_length=1, description="e.g. 'PricedLV', 'onlv_export', 'StructuredTender'"
    )
    checked_at: datetime = Field(default_factory=utc_now)
    validator_version: Optional[str] = None
    rules_run: list[str] = Field(
        default_factory=list, description="Rule codes evaluated, for audit completeness"
    )
    violations: list[Violation] = Field(default_factory=list)

    @model_validator(mode="after")
    def _unique_violation_ids(self) -> "ComplianceReport":
        seen: set[str] = set()
        for violation in self.violations:
            if violation.violation_id in seen:
                raise ValueError(f"duplicate violation_id {violation.violation_id}")
            seen.add(violation.violation_id)
        return self

    # -- verdict ---------------------------------------------------------

    def by_severity(self, severity: Severity) -> list[Violation]:
        return [v for v in self.violations if v.severity is severity]

    @property
    def ko_violations(self) -> list[Violation]:
        return self.by_severity(Severity.KO)

    @property
    def warnings(self) -> list[Violation]:
        return self.by_severity(Severity.WARNING)

    @property
    def export_blocked(self) -> bool:
        """THE gate. True when any KO violation is present."""
        return any(v.is_blocking for v in self.violations)

    @property
    def passed(self) -> bool:
        """No KO violations. WARNINGs do not fail the report."""
        return not self.export_blocked

    @property
    def unacknowledged_warnings(self) -> list[Violation]:
        return [v for v in self.warnings if not v.acknowledged_by]

    def assert_exportable(self) -> None:
        """Raise unless export may proceed. T08 MUST call this first."""
        if self.export_blocked:
            codes = ", ".join(v.code for v in self.ko_violations)
            raise ValueError(
                f"export blocked by {len(self.ko_violations)} KO violation(s): {codes}"
            )

    def summary(self) -> dict[str, int]:
        return {
            "KO": len(self.ko_violations),
            "WARNING": len(self.warnings),
            "INFO": len(self.by_severity(Severity.INFO)),
        }


__all__ = [
    "BLOCKING_SEVERITIES",
    "ComplianceReport",
    "RuleDomain",
    "Severity",
    "Violation",
]
