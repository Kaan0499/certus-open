"""Tender store: persist a parsed StructuredTender into the tenders table.

The full contract model lands in ``tenders.parsed_data`` JSONB; the columns
(title, status, master_library, source_file_sha) are the queryable summary.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db.models import MasterLibrary, Tender, TenderStatus
from spec.contracts.tender import StructuredTender


def _infer_master_library(tender: StructuredTender) -> MasterLibrary | None:
    """Best-effort LB library detection from position lb_references."""
    codes = {p.lb_reference for p in tender.positions if p.lb_reference is not None}
    if any("LB-HB" in c or "HB" in c.upper().replace(" ", "")[:6] for c in codes):
        return MasterLibrary.LB_HB
    if any("LB-HT" in c for c in codes):
        return MasterLibrary.LB_HT
    if any("LB-VI" in c for c in codes):
        return MasterLibrary.LB_VI
    return None


async def create_tender(
    session: AsyncSession,
    *,
    org_id: uuid.UUID,
    tender: StructuredTender,
    source_file_sha: str,
    source_file_path: str | None = None,
    uploaded_by: uuid.UUID | None = None,
) -> Tender:
    """Insert a tender record for a freshly parsed .ONLV."""
    row = Tender(
        org_id=org_id,
        title=tender.title,
        source_file_sha=source_file_sha,
        master_library=_infer_master_library(tender),
        status=TenderStatus.PARSED,
        parsed_data=tender.model_dump(mode="json"),
        source_file_path=source_file_path,
        uploaded_by=uploaded_by,
    )
    session.add(row)
    await session.flush()
    return row


async def get_tender_by_sha(session: AsyncSession, *, org_id: uuid.UUID, sha: str) -> Tender | None:
    stmt = select(Tender).where(Tender.org_id == org_id, Tender.source_file_sha == sha)
    result = await session.execute(stmt)
    return result.scalar_one_or_none()


__all__ = ["create_tender", "get_tender_by_sha"]
