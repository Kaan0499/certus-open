"""TenderNotice - structured metadata about a public tender notice.

This is the ingestion-side model (NOT the same as ``StructuredTender``,
which describes a parsed .ONLV). It lives here because ``spec/contracts/`` is
frozen; it mirrors the ``tender_notices`` table so the ingest pipeline can
validate before persisting.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field

from db.models.enums import NoticeSource, ProcedureType, ThresholdType


class ContractingAuthority(BaseModel):
    """Name + identifier of the authority publishing the notice."""

    name: str
    identifier: str | None = None


class TenderNotice(BaseModel):
    """One public tender notice (metadata only, never the LV itself)."""

    notice_id: str = Field(..., description="unique across sources")
    source: NoticeSource
    source_url: str
    title: str
    description: str | None = None
    cpv_codes: list[str] = Field(default_factory=list)
    country: str = "AT"
    contracting_authority: ContractingAuthority | None = None
    estimated_value: Decimal | None = None
    currency: str | None = None
    deadline: datetime | None = None
    publication_date: datetime | None = None
    threshold_type: ThresholdType | None = None
    procedure_type: ProcedureType | None = None
    award_result: dict | None = None
    raw_xml: dict | None = None
    ingested_at: datetime | None = None

    @property
    def is_construction(self) -> bool:
        """True if any CPV code falls in the construction block (45xxxxxx)."""
        return any(str(code).startswith("45") for code in self.cpv_codes)


__all__ = ["ContractingAuthority", "TenderNotice"]
