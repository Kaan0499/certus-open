"""Compliance store: persist a ComplianceReport into compliance_reports.

``export_blocked`` is computed at write time from the contract report (any KO
=> blocked) and stored - the persisted gate verdict.
"""

from __future__ import annotations

import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from db.models import ComplianceReport
from spec.contracts.compliance import ComplianceReport as ContractReport


async def create_compliance_report(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    report: ContractReport,
    priced_lv_id: uuid.UUID,
    tender_id: uuid.UUID,
) -> ComplianceReport:
    row = ComplianceReport(
        org_id=org_id,
        priced_lv_id=priced_lv_id,
        tender_id=tender_id,
        violations=[v.model_dump(mode="json") for v in report.violations],
        export_blocked=report.export_blocked,
        rules_run=list(report.rules_run),
    )
    session.add(row)
    await session.flush()
    return row


__all__ = ["create_compliance_report"]
