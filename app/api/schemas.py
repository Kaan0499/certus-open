"""T10: FastAPI request/response models, typed to the frozen contracts.

Every response type that has a contract twin uses it directly (StructuredTender,
PricedLV, ComplianceReport); the API envelope types are defined here.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from spec.contracts.compliance import ComplianceReport
from spec.contracts.priced import Preisspiegel, PricedLV
from spec.contracts.supplier import Supplier
from spec.contracts.tender import StructuredTender


class UploadTenderRequest(BaseModel):
    """Body of POST /api/v1/tenders/upload: the raw .ONLV XML text."""

    model_config = {"extra": "forbid"}

    xml: str = Field(..., min_length=1, description="The .ONLV XML document")
    source_document_id: str | None = Field(
        None, min_length=1, description="Stable id of the source artifact"
    )


class HttpReplyInput(BaseModel):
    """One supplier reply as submitted over HTTP (no callable can travel)."""

    model_config = {"extra": "forbid"}

    request_id: str = Field(..., min_length=1)
    text_export: str = Field(..., min_length=1)


class RunPipelineRequest(BaseModel):
    """Body of POST /api/v1/pipelines/{id}/run.

    Supplies the supplier list (T03/T04) and the replies (T05). The LLM
    ``model_call`` and the T07 ``rulebook_call`` are injected into the app at
    ``create_app`` time - never transported over HTTP.

    ``gate`` (default True) keeps the historical reconcile+gate behavior; with
    ``gate=False`` the run pauses at RECONCILED so the review flow can fill
    unpriced positions from the vault before the compliance gate runs.
    """

    model_config = {"extra": "forbid"}

    suppliers: list[Supplier] = Field(default_factory=list)
    replies: list[HttpReplyInput] = Field(default_factory=list)
    gate: bool = True


class ApproveRequest(BaseModel):
    """Body of POST /api/v1/pipelines/{id}/approve."""

    model_config = {"extra": "forbid"}

    reviewer: str = Field(..., min_length=1, description="Human who confirms the release")


class VaultFillsRequest(BaseModel):
    """Body of POST /api/v1/pipelines/{id}/vault-fills.

    ``reviewer`` is only a dev-mode fallback: with JWT auth enabled the
    authenticated user's email is always used (never the body value).
    """

    model_config = {"extra": "forbid"}

    reviewer: str | None = Field(
        None, min_length=1, description="Fallback reviewer when the request is anonymous (dev mode)"
    )


class VaultFillsResult(BaseModel):
    """Result of POST /api/v1/pipelines/{id}/vault-fills."""

    filled: list[str] = Field(default_factory=list)
    remaining_unpriced: list[str] = Field(default_factory=list)


class ViolationAckResponse(BaseModel):
    """Response of POST /api/v1/pipelines/{id}/violations/{vid}/acknowledge."""

    id: str
    acknowledged_by: str | None = None


class TenderUploadResponse(BaseModel):
    """Result of uploading + ingesting a .ONLV.

    Carries the pipeline identity AND the UI contract fields
    (``tender_id`` aliases ``pipeline_id``; the summary fields mirror
    ``TenderUploadResult`` in app/web/src/api/types.ts).
    """

    pipeline_id: str
    stage: str
    tender: StructuredTender
    tender_id: str = ""
    source_document_id: str | None = None
    title: str | None = None
    auftraggeber: str | None = None
    position_count: int = 0
    trade_package_count: int | None = None
    price_status: str | None = None
    onlv_version: str | None = None


class UngroundedOffer(BaseModel):
    """A quote line that could not be anchored to a citation.

    ``quantity``/``unit`` prefer the quote line's own restatement and fall
    back to the LV position's values (same position - LV data, never
    invented); both are ``None`` when neither side states them. ``total`` is
    ``unit_price x quantity`` (HALF_UP to the cent) and is only set when a
    quantity exists.
    """

    model_config = {"extra": "forbid"}

    position_number: str
    supplier_id: str
    quote_id: str
    unit_price: float
    confidence: float
    reason: str = "ungrounded"
    quantity: float | None = None
    unit: str | None = None
    total: float | None = None


class ReviewBundle(BaseModel):
    """GET /api/v1/tenders/{tender_id}/review - everything the review screen renders.

    ``positions_text`` maps position_number -> langtext for every priced
    position whose LV position carries a non-empty langtext (the frozen
    ``PricedPosition`` has no langtext field; this is the transport for it).
    """

    priced_lv: PricedLV
    report: ComplianceReport
    ungrounded_offers: list[UngroundedOffer] = Field(default_factory=list)
    suppliers: list[Supplier] = Field(default_factory=list)
    positions_text: dict[str, str] = Field(default_factory=dict)


class PreisspiegelBundle(BaseModel):
    """GET /api/v1/tenders/{tender_id}/preisspiegel - Preisspiegel + suppliers."""

    preisspiegel: Preisspiegel
    suppliers: list[Supplier] = Field(default_factory=list)


class ExportRequest(BaseModel):
    """Body of POST /api/v1/tenders/{tender_id}/export.

    The human confirmation travels in the request: ``approved_by`` is the
    reviewer who releases the priced .ONLV for export (T08 AC).
    """

    model_config = {"extra": "forbid"}

    approved_by: str = Field(..., min_length=1)
    approved_at: str | None = Field(None, description="Client-side stamp, informational")


class ExportResult(BaseModel):
    """Response of POST /api/v1/tenders/{tender_id}/export - the priced .ONLV."""

    filename: str
    content: str
    report: ComplianceReport


class PipelineStatusResponse(BaseModel):
    """Snapshot of one pipeline for the human-review layer."""

    pipeline_id: str
    stage: str
    halted: bool
    position_count: int
    package_count: int | None = None
    request_count: int = 0
    request_ids: list[str] = Field(default_factory=list)
    quote_count: int = 0
    priced_position_count: int | None = None
    unpriced_count: int | None = None
    vault_fill_available: int = 0
    export_blocked: bool | None = None
    export_ready: bool = False
    report: ComplianceReport | None = None
    ko_violation_codes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PricedLVResponse(BaseModel):
    """The reconciled PricedLV, typed to the frozen contract."""

    priced_lv: PricedLV
    unpriced_ids: list[str]
