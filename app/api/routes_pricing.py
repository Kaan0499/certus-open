"""Pricing engine API (DB-backed).

    from app.api.routes_pricing import create_pricing_router
    app.include_router(create_pricing_router())

Every request resolves the acting org via ``get_tenant_id`` (dev header stub,
authenticated membership in production) and serves the org-scoped vault plus
the pricing agent on the SAME request session (never a new session factory).
The LLM gateway is NOT wired here: ``PricingAgent(model_call=None)`` runs the
deterministic offline path only. Prices travel as STRING (Decimal -> str) or
JSON null, per the contract; the curated EBV/OEBRV class tables are global
(read-only) rows. Human confirm/correct feedback is written back through
``VaultRepository.write_back`` with ``provenance=user-confirmed`` (P2) and a
400 when the record does not belong to the acting org. Both endpoints also
append a durable audit-ledger row (role=human): confirm as ``decision``,
correct as ``human_override``. Every suggestion, acceptance and correction
additionally leaves a D11 PricingEvent trail (same request transaction):
suggest records the suggestion+confidence event, confirm/correct record the
paired accept/edit event — the calibration input D11 feeds on.
"""

from __future__ import annotations

import uuid
from datetime import date as _date
from datetime import timedelta
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from core.organizations import get_org_market
from db.models import AuditLog, PipelineRun, Tender
from db.models import Supplier as SupplierRow
from db.models.data_strategy_events import PricingEvent
from db.models.domain_knowledge import Regulation, RegulationClass
from db.models.enums import (
    AuditEvent,
    AuditRole,
    PipelineStage,
    PricingEventType,
    VaultFeedbackAction,
)
from db.models.vault import VaultFeedback, VaultRecord
from domains.construction.domain_knowledge import classify
from domains.construction.domain_knowledge.seed import CORPUS
from domains.construction.integration import record_accept, record_edit, record_suggestion
from domains.construction.pricing_agent import PricingAgent, PricingQuery
from domains.construction.pricing_agent.calibration import calibration_report
from domains.construction.pricing_agent.decision import CONFIRM_COUNT_N
from domains.construction.pricing_agent.decision import route as route_suggestion
from domains.construction.pricing_agent.retrieval import SIM_HIGH, retrieve
from domains.construction.pricing_agent.scorer import SCORE_THRESHOLD, W_RECENCY, W_SIM
from domains.construction.supplier_match import PriceRequestError, create_price_request
from domains.construction.supplier_match.price_request import DEFAULT_TOKEN_TTL_DAYS
from domains.construction.vault import PositionInput, Provenance, ingest_positions
from domains.construction.vault.repository import ATLAS_SOURCE_EXAMPLE, VaultRepository
from spec.contracts.base import utc_now
from spec.contracts.packaging import PackageLine, Trade, TradePackage
from spec.contracts.supplier import PriceRequest
from spec.contracts.supplier import Supplier as SupplierContract

from .deps import auth_guard, get_session, get_tenant_id

#: Contract: provenance for API-ingested positions (doc ref = the ingest call).
_API_PROVENANCE_DOC = "api-ingest"

#: Regions POST /vault/seed-from-atlas accepts (validated case-insensitively).
_ATLAS_SEED_REGIONS = frozenset({"DE", "AT", "BY"})

#: Pricing-RFQ drafts live on ONE synthetic org pipeline (tender sha marked
#: "pricing-rfq") so the existing Preisanfragen surface (GET /api/v1/outreach,
#: which reads pipelines.state_data) lists them as status="draft" without a
#: migration or a new listing endpoint. Dispatch NEVER happens here.
_RFQ_PIPELINE_ID = "pricing-rfq"
_RFQ_TENDER_SHA = "pricing-rfq"
_RFQ_TENDER_TITLE = "Preisanfragen (Preiskalkulation)"
_RFQ_UNASSIGNED_SUPPLIER = "unassigned"

#: GET /pricing/rfq/drafts caps the listing (UI overview, not an export).
_RFQ_DRAFTS_LIMIT = 100


# -- wire models ---------------------------------------------------------------


class VaultPositionIn(BaseModel):
    """One priced position to persist (POST /api/v1/vault/ingest)."""

    position_text: str = Field(..., min_length=1, max_length=2000)
    gaeb_code: str | None = Field(None, max_length=64)
    unit: str = Field("", max_length=16)
    price_raw: Decimal
    date: _date = Field(default_factory=_date.today)
    supplier: str | None = Field(None, max_length=255)
    project: str | None = Field(None, max_length=255)


class IngestRequest(BaseModel):
    """Body of POST /api/v1/vault/ingest."""

    positions: list[VaultPositionIn] = Field(..., min_length=1)
    source_doc: str | None = Field(None, max_length=255)


class IngestResponse(BaseModel):
    """Result of POST /api/v1/vault/ingest."""

    ingested: int


class VaultRecordOut(BaseModel):
    """One vault record as the contract wires it (prices as strings)."""

    id: str
    position_text: str
    gaeb_code: str | None
    unit: str
    price_raw: str
    price_valorized: str | None
    date: str
    supplier: str | None
    project: str | None
    provenance: dict[str, Any]
    quality: list[str]


class VaultResponse(BaseModel):
    """Result of GET /api/v1/vault."""

    records: list[VaultRecordOut] = Field(default_factory=list)


class AtlasSeedRequest(BaseModel):
    """Body of POST /api/v1/vault/seed-from-atlas."""

    atlas_source: str = Field(..., min_length=1, max_length=50)
    trade: str | None = Field(None, max_length=30)
    region: str | None = Field(None, max_length=10)


class AtlasSeedResponse(BaseModel):
    """Result of POST /api/v1/vault/seed-from-atlas (plan §7.4)."""

    seeded: int
    skipped_existing: int
    errors: list[str] = Field(default_factory=list)


class SuggestPositionIn(BaseModel):
    """One position to price (POST /api/v1/pricing/suggest)."""

    position_text: str = Field(..., min_length=1, max_length=2000)
    gaeb_code: str | None = Field(None, max_length=64)
    unit: str = Field("", max_length=16)


class SuggestRequest(BaseModel):
    """Body of POST /api/v1/pricing/suggest (tender_date optional -> today)."""

    positions: list[SuggestPositionIn] = Field(..., min_length=1)
    tender_date: _date | None = None


class SuggestionOut(BaseModel):
    """One priced suggestion (``class`` is a Python keyword -> alias)."""

    model_config = {"populate_by_name": True}

    position_text: str
    class_: str | None = Field(None, alias="class")
    class_conf: float | None = None
    price: str | None = None
    confidence: float
    mode: str  # fast_path | cot | offline_stub | flagged
    vetoes: list[str] = Field(default_factory=list)
    flags: list[str] = Field(default_factory=list)
    citation: dict[str, Any] | None = None
    action: str  # prefill_confirm | supplier_rfq | manual
    action_reason: str


class SuggestResponse(BaseModel):
    """Result of POST /api/v1/pricing/suggest."""

    suggestions: list[SuggestionOut] = Field(default_factory=list)


class GroundedAnswerRequest(BaseModel):
    """Body of POST /api/v1/pricing/grounded-answer.

    ``question`` is the supplier's follow-up (demo context for the printed
    Q&A); the deterministic answer is composed over the POSITION text — no
    LLM parses the question.
    """

    position_text: str = Field(..., min_length=1, max_length=2000)
    question: str = Field(..., min_length=1, max_length=2000)
    tender_date: _date | None = None


class GroundedCitationOut(BaseModel):
    """The one vault record the answer cites (never guess, always cite)."""

    record_id: str
    source_doc: str
    gaeb_code: str | None
    unit: str
    price: str
    date: str


class GroundedClassOut(BaseModel):
    """The curated class the position classified into (null when flagged)."""

    system: str
    code: str
    label: str


class GroundedAnswerResponse(BaseModel):
    """Result of POST /api/v1/pricing/grounded-answer."""

    model_config = {"populate_by_name": True}

    answer: str
    grounded: bool
    citation: GroundedCitationOut | None = None
    class_: GroundedClassOut | None = Field(None, alias="class")
    confidence: float
    market: str


class ConfirmRequest(BaseModel):
    """Body of POST /api/v1/pricing/confirm (human accept of a suggestion)."""

    record_id: str
    price: Decimal
    note: str | None = Field(None, max_length=2000)


class CorrectRequest(BaseModel):
    """Body of POST /api/v1/pricing/correct (human correction)."""

    record_id: str
    corrected_price: Decimal
    note: str | None = Field(None, max_length=2000)


class FeedbackResponse(BaseModel):
    """Result of confirm/correct: the D4 feedback row id."""

    ok: bool
    feedback_id: str


class RfqRequest(BaseModel):
    """Body of POST /api/v1/pricing/rfq (engine-suggested supplier RFQ)."""

    position_text: str = Field(..., min_length=1, max_length=2000)
    unit: str | None = Field(None, max_length=16)
    gaeb_code: str | None = Field(None, max_length=64)
    vetoes: list[str] = Field(default_factory=list)
    supplier_id: str | None = Field(None, max_length=64)
    note: str | None = Field(None, max_length=2000)


class RfqResponse(BaseModel):
    """Result of POST /api/v1/pricing/rfq: a DRAFT request, never dispatched."""

    request_id: str
    state: str
    supplier_id: str | None = None


class RfqDraftOut(BaseModel):
    """One pricing-RFQ draft (GET /api/v1/pricing/rfq/drafts)."""

    request_id: str
    position_text: str
    gaeb_code: str | None
    status: str
    created_at: str


class RfqDraftsResponse(BaseModel):
    """Result of GET /api/v1/pricing/rfq/drafts: drafts, newest first."""

    drafts: list[RfqDraftOut] = Field(default_factory=list)


class ClassOut(BaseModel):
    """One curated class (GET /api/v1/pricing/classes)."""

    system: str
    code: str
    label: str
    effective_from: _date
    obsolete_from: _date | None


class RegulationOut(BaseModel):
    """One curated regulation (GET /api/v1/pricing/classes)."""

    system: str
    ref: str
    effective_from: _date


class CostRangeOut(BaseModel):
    """One curated gate-fee range (€/t, confidence-tagged reference data)."""

    material: str
    classes: list[str] = Field(default_factory=list)
    eur_per_tonne_min: float
    eur_per_tonne_max: float
    confidence: str


class ClassesResponse(BaseModel):
    """Global curated domain knowledge (read-only)."""

    classes: list[ClassOut] = Field(default_factory=list)
    regulations: list[RegulationOut] = Field(default_factory=list)
    cost_ranges: list[CostRangeOut] = Field(default_factory=list)


class CalibrationStatsOut(BaseModel):
    """Observed D11 outcome statistics (GET /api/v1/pricing/calibration)."""

    total_suggestions: int
    accepts: int
    edits: int
    flags: int
    sample_size: int
    accept_rate: float
    edit_rate: float
    flag_rate: float
    mean_confidence_accepted: float | None
    mean_confidence_edited: float | None
    p25_confidence_accepted: float | None
    p75_confidence_edited: float | None
    mean_price_deviation: float | None


class CalibrationRecommendationOut(BaseModel):
    """Advisory engine-constant recommendation (never applied by the API)."""

    threshold: float
    confirm_count_n: int | None
    rationale: str


class CalibrationResponse(BaseModel):
    """Result of GET /api/v1/pricing/calibration (report-only)."""

    status: str  # ok | insufficient_data
    org_id: str
    stats: CalibrationStatsOut
    recommendation: CalibrationRecommendationOut | None
    constants_in_effect: dict[str, float]


# -- helpers -------------------------------------------------------------------


def _price_str(value: Decimal | None) -> str | None:
    """Decimal -> string (or null), trailing zeros trimmed ("80.0000" -> "80")."""
    if value is None:
        return None
    text = f"{value:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _vault_record_out(record: VaultRecord) -> VaultRecordOut:
    return VaultRecordOut(
        id=str(record.id),
        position_text=record.position_text,
        gaeb_code=record.gaeb_code,
        unit=record.unit,
        price_raw=_price_str(record.price_raw),
        price_valorized=_price_str(record.price_valorized),
        date=record.date.isoformat(),
        supplier=record.supplier,
        project=record.project,
        provenance=record.provenance or {},
        quality=list(record.quality or []),
    )


def _ensure_org(session: Session, org_id: str) -> None:
    """Auto-create an ephemeral org row (vault FK) for a fresh tenant.

    Matches the suppliers-router pattern: the default org_id from
    ``get_tenant_id`` may not exist yet, and vault_records.org_id is a FK.
    """
    import uuid as _uuid

    from db.models import Organization

    org_uuid = _uuid.UUID(str(org_id))
    if session.get(Organization, org_uuid) is None:
        session.add(
            Organization(
                id=org_uuid,
                name="Ephemeral Org",
                slug=f"ephemeral-{org_uuid.hex[:12]}",
            )
        )
        session.flush()


def _write_back_or_400(
    session: Session,
    org_id: str,
    record_id: str,
    action: VaultFeedbackAction,
    price: Decimal,
    note: str | None,
):
    """D4 write-back, mapped to the contract's 400 on a foreign record."""
    try:
        return VaultRepository(session, org_id).write_back(record_id, action, price, note=note)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _latest_suggestion_event(session: Session, org_id: str, record_id: str) -> PricingEvent | None:
    """The most recent suggestion event whose citation CITES this record.

    Confirm/correct only carries the vault record id, and the reviewer
    confirms exactly the record a suggestion cited - so the cited record id
    is the pairing key reconstructible at confirm time (the D6 cache key
    travels inside the suggestion payload, see :func:`record_suggestion`).
    """
    stmt = (
        select(PricingEvent)
        .where(
            PricingEvent.org_id == uuid.UUID(str(org_id)),
            PricingEvent.event_type == PricingEventType.SUGGESTION.value,
            PricingEvent.suggestion["citation"]["record_id"].as_string() == record_id,
        )
        .order_by(PricingEvent.created_at.desc())
        .limit(1)
    )
    return session.scalars(stmt).first()


def _record_feedback_event(
    session: Session,
    org_id: str,
    *,
    record: VaultRecord,
    action: VaultFeedbackAction,
    price: Decimal,
    note: str | None,
    feedback: VaultFeedback,
) -> PricingEvent:
    """D11 accept/edit event for one human confirm/correct decision.

    Pairs with the most recent suggestion event that cited the confirmed
    record (via :func:`record_accept` / :func:`record_edit`, so the original
    confidence travels into calibration); a record without a suggestion
    trail is still captured (unpaired, vault-record context). Both paths
    ride the request session, so the event commits transactionally with the
    D4 write-back and the audit row.
    """
    original = _latest_suggestion_event(session, org_id, str(record.id))
    payload = {"feedback_id": str(feedback.id), "vault_record_id": str(record.id)}
    accepted = action is VaultFeedbackAction.ACCEPTED
    if original is None:
        event = PricingEvent(
            org_id=uuid.UUID(str(org_id)),
            event_type=PricingEventType.ACCEPT.value if accepted else PricingEventType.EDIT.value,
            position_text=record.position_text,
            gaeb_code=record.gaeb_code,
            suggestion=None if accepted else {"corrected_price": str(price)},
            payload=payload,
            note=note,
        )
        session.add(event)
    elif accepted:
        event = record_accept(session, org_id, str(original.id), note=note)
        event.payload = payload
    else:
        # Prices travel as the contract's string form (D11 stores str(corrected)).
        event = record_edit(session, org_id, str(original.id), str(price), note=note)
        event.payload = payload
    session.flush()
    return event


def _append_pricing_audit(
    request: Request,
    org_id: str,
    *,
    task_id: str,
    summary: str,
    event: AuditEvent,
    role: AuditRole = AuditRole.HUMAN,
    session: Session | None = None,
) -> None:
    """Append one org-scoped audit row, transactionally with the request.

    When ``session`` (the request-scoped session) is passed, the row is
    added to THAT transaction and committed with it - no orphaned audit
    entry when the main write rolls back, no missing audit when the main
    commit succeeds and the audit write then fails. Without ``session``
    the legacy fresh-session behavior applies (standalone callers).
    """
    if session is not None:
        # The request session already carries the app.tenant_id GUC
        # (set by get_tenant_id) and commits via the get_session wrapper.
        session.add(
            AuditLog(
                org_id=uuid.UUID(str(org_id)),
                task_id=task_id,
                agent_id="certus-pricing-api",
                model="certus-pricing-api",
                role=role,
                event=event,
                summary=summary,
            )
        )
        session.flush()
        return
    with request.app.state.session_factory() as standalone:
        standalone.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"),
            {"t": str(org_id)},
        )
        standalone.add(
            AuditLog(
                org_id=uuid.UUID(str(org_id)),
                task_id=task_id,
                agent_id="certus-pricing-api",
                model="certus-pricing-api",
                role=role,
                event=event,
                summary=summary,
            )
        )
        standalone.commit()


def _rfq_package(body: RfqRequest) -> TradePackage:
    """The single-position draft package the RFQ asks about (T04 shape)."""
    return TradePackage(
        tender_id=_RFQ_PIPELINE_ID,
        trade=Trade.SONSTIGES,
        name=body.position_text[:120],
        lines=[PackageLine(position_number=body.gaeb_code or body.position_text[:80])],
    )


def _rfq_texts(body: RfqRequest) -> tuple[str, str]:
    """German draft subject + body carrying the position hint and vetoes."""
    # The GAEB code is part of the draft identity - two positions with
    # the same short text but different codes are DIFFERENT drafts (and
    # the reviewer sees at a glance which position the draft is for).
    subject_text = (
        f"{body.position_text} ({body.gaeb_code})" if body.gaeb_code else body.position_text
    )
    subject = f"Preisanfrage (Entwurf): {subject_text}"[:200]
    lines = [f"Position: {body.position_text}"]
    if body.unit:
        lines.append(f"Einheit: {body.unit}")
    if body.gaeb_code:
        lines.append(f"GAEB: {body.gaeb_code}")
    if body.vetoes:
        lines.append(f"Einwände der Preis-Engine: {', '.join(body.vetoes)}")
    if body.note:
        lines.append(f"Notiz: {body.note}")
    lines.append("Entwurf — Versand nur über den Bereich Preisanfragen.")
    return subject, "\n".join(lines)[:8000]


def _rfq_pipeline_row(session: Session, org_id: str) -> PipelineRun:
    """Get-or-create the org's one pricing-RFQ pipeline (state_data holder)."""
    org_uuid = uuid.UUID(str(org_id))
    row = session.scalars(
        select(PipelineRun)
        .join(Tender, PipelineRun.tender_id == Tender.id)
        .where(PipelineRun.org_id == org_uuid, Tender.source_file_sha == _RFQ_TENDER_SHA)
    ).first()
    if row is None:
        tender = Tender(
            org_id=org_uuid,
            title=_RFQ_TENDER_TITLE,
            source_file_sha=_RFQ_TENDER_SHA,
            parsed_data={},
        )
        session.add(tender)
        session.flush()
        row = PipelineRun(
            org_id=org_uuid,
            tender_id=tender.id,
            stage=PipelineStage.CREATED,
            state_data={"pipeline_id": _RFQ_PIPELINE_ID, "stage": "created", "requests": []},
        )
        session.add(row)
        session.flush()
    return row


def _rfq_pipeline_requests(session: Session, org_id: str) -> list[dict]:
    """The org's persisted RFQ drafts from the pipeline state_data blob."""
    row = _rfq_pipeline_row(session, org_id)
    return list((row.state_data or {}).get("requests") or [])


def _rfq_draft_dicts(session: Session, org_id: str) -> list[dict]:
    """The org's persisted RFQ draft dumps, READ-ONLY (no get-or-create).

    Unlike :func:`_rfq_pipeline_requests` this never creates the pricing-RFQ
    pipeline - a listing GET must not write rows for a fresh org.
    """
    rows = session.scalars(
        select(PipelineRun)
        .join(Tender, PipelineRun.tender_id == Tender.id)
        .where(
            PipelineRun.org_id == uuid.UUID(str(org_id)),
            Tender.source_file_sha == _RFQ_TENDER_SHA,
        )
    ).all()
    return [req for row in rows for req in ((row.state_data or {}).get("requests") or [])]


def _rfq_draft_out(draft: dict) -> RfqDraftOut:
    """Map a persisted PriceRequest dump to a drafts-list row.

    position_text/gaeb_code travel inside the rendered draft (``_rfq_texts``
    is the only writer of this pipeline), so they are read back from the
    "Position:"/"GAEB:" lines of body_preview - the subject alone would
    truncate at 200 chars. Fallback: the subject after its prefix.
    """
    position_text = ""
    gaeb_code: str | None = None
    for line in str(draft.get("body_preview") or "").split("\n"):
        if line.startswith("Position: ") and not position_text:
            position_text = line[len("Position: ") :]
        elif line.startswith("GAEB: "):
            gaeb_code = line[len("GAEB: ") :]
    if not position_text:
        position_text = str(draft.get("subject") or "")
    return RfqDraftOut(
        request_id=str(draft.get("request_id", "")),
        position_text=position_text,
        gaeb_code=gaeb_code,
        status=str(draft.get("status", "")),
        created_at=str(draft.get("created_at") or ""),
    )


def _persist_rfq_draft(session: Session, org_id: str, rfq: PriceRequest) -> None:
    """Append the draft PriceRequest to the org's RFQ pipeline state_data.

    The pipeline store (not the outbox) is the durable surface: the Preisanfragen
    screen rehydrates requests from ``pipelines.state_data``. No outbox entry is
    written - the draft is never dispatched here.
    """
    row = _rfq_pipeline_row(session, org_id)
    state = dict(row.state_data or {})
    state["pipeline_id"] = _RFQ_PIPELINE_ID
    state["stage"] = "created"
    state["requests"] = [*(state.get("requests") or []), rfq.model_dump(mode="json")]
    row.state_data = state
    session.flush()


def create_pricing_router() -> APIRouter:
    """Build the pricing engine router (org-scoped per request)."""
    router = APIRouter(prefix="/api/v1", tags=["pricing"])

    @router.get("/pricing/classes", response_model=ClassesResponse)
    def pricing_classes(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> ClassesResponse:
        """GET /api/v1/pricing/classes - curated global class tables."""
        classes = session.scalars(select(RegulationClass)).all()
        regulations = session.scalars(select(Regulation)).all()
        return ClassesResponse(
            classes=[
                ClassOut(
                    system=c.system,
                    code=c.code,
                    label=c.label,
                    effective_from=c.effective_from,
                    obsolete_from=c.obsolete_from,
                )
                for c in classes
            ],
            regulations=[
                RegulationOut(system=r.system, ref=r.ref, effective_from=r.effective_from)
                for r in regulations
            ],
            cost_ranges=[
                CostRangeOut(
                    material=r.material,
                    classes=list(r.classes),
                    eur_per_tonne_min=r.eur_per_tonne_min,
                    eur_per_tonne_max=r.eur_per_tonne_max,
                    confidence=r.confidence,
                )
                for r in CORPUS.cost_ranges
            ],
        )

    @router.get("/vault", response_model=VaultResponse)
    def vault_list(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> VaultResponse:
        """GET /api/v1/vault - this org's vault records, newest first."""
        records = VaultRepository(session, org_id).candidates(limit=200)
        return VaultResponse(records=[_vault_record_out(r) for r in records])

    @router.post("/vault/ingest", response_model=IngestResponse)
    def vault_ingest(
        body: IngestRequest,
        request: Request,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> IngestResponse:
        """POST /api/v1/vault/ingest - persist priced positions (D3 pipeline).

        ``source_doc`` (optional) labels the provenance document for the whole
        batch — default "api-ingest"; demo seeds use "demo-lv-2025.xlsx" so
        the UI can surface the demo-data note honestly.
        """
        _ensure_org(session, org_id)
        doc = body.source_doc or _API_PROVENANCE_DOC
        inputs = [
            PositionInput(
                position_text=p.position_text,
                gaeb_code=p.gaeb_code,
                unit=p.unit,
                price_raw=p.price_raw,
                date=p.date,
                provenance=Provenance(source="api", doc=doc),
                supplier=p.supplier,
                project=p.project,
            )
            for p in body.positions
        ]
        report = ingest_positions(session, org_id, inputs)
        _append_pricing_audit(
            request,
            org_id,
            task_id="vault-ingest",
            summary=(
                f"Ingested {report.ingested} positions "
                f"(source_doc={doc!r}, duplicates_skipped={report.duplicates_skipped})"
            ),
            event=AuditEvent.PROGRESS,
            role=AuditRole.WORKER,
            session=session,
        )
        return IngestResponse(ingested=report.ingested)

    @router.post("/vault/seed-from-atlas", response_model=AtlasSeedResponse)
    def vault_seed_from_atlas(
        body: AtlasSeedRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> AtlasSeedResponse:
        """POST /api/v1/vault/seed-from-atlas - seed this org's vault from the atlas.

        Projects the packaged example reference entries (plan §5.4) into
        org-scoped LOW-confidence vault records — reference prices,
        never confirmed quotes. Idempotent per org (normalized position text);
        optional trade/region filters. Unknown atlas sources and invalid
        regions are 422; a single bad entry lands in ``errors`` (never a 500).
        """
        if body.atlas_source != ATLAS_SOURCE_EXAMPLE:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Unbekannte Atlas-Quelle {body.atlas_source!r} — "
                    f"unterstützt wird nur '{ATLAS_SOURCE_EXAMPLE}'."
                ),
            )
        if body.region is not None and body.region.strip().upper() not in _ATLAS_SEED_REGIONS:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Ungültige Region {body.region!r} — erlaubt sind "
                    f"{', '.join(sorted(_ATLAS_SEED_REGIONS))}."
                ),
            )
        _ensure_org(session, org_id)
        try:
            report = VaultRepository(session, org_id).seed_from_atlas(
                atlas_source=body.atlas_source, trade=body.trade, region=body.region
            )
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return AtlasSeedResponse(
            seeded=report.seeded,
            skipped_existing=report.skipped_existing,
            errors=report.errors,
        )

    @router.post("/pricing/suggest", response_model=SuggestResponse)
    def pricing_suggest(
        body: SuggestRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> SuggestResponse:
        """POST /api/v1/pricing/suggest - offline price suggestions (no LLM).

        Per position: retrieve -> score -> route (D5..D8), with the curated
        class classification attached from the domain-knowledge agent. The
        org's market (P1b: "at" | "de") selects the regulation rows both the
        engine and the attached classification resolve over.
        """
        tender_date = body.tender_date or _date.today()
        market = get_org_market(org_id, session)
        agent = PricingAgent(session, org_id, model_call=None)
        vault = VaultRepository(session, org_id)
        confirmed_count = vault.accepted_feedback_count()
        suggestions: list[SuggestionOut] = []
        for pos in body.positions:
            query = PricingQuery(
                position_text=pos.position_text, gaeb_code=pos.gaeb_code, unit=pos.unit
            )
            suggestion = agent.suggest(query, tender_date, market=market)
            decision = route_suggestion(suggestion, confirmed_count=confirmed_count)
            # D11: every routed suggestion leaves its event trail (suggestion
            # -> confidence -> accept/edit/flag) on the SAME request
            # transaction - the calibration input this engine feeds on.
            record_suggestion(
                session,
                org_id,
                query,
                suggestion,
                extra={"action": decision.action, "action_reason": decision.reason},
            )
            classified = classify(pos.position_text, tender_date, session=session, market=market)
            price = decision.ep if decision.ep is not None else suggestion.price
            suggestions.append(
                SuggestionOut(
                    position_text=pos.position_text,
                    class_=classified.class_,
                    class_conf=classified.conf,
                    price=_price_str(price),
                    confidence=suggestion.confidence,
                    mode=suggestion.mode,
                    vetoes=list(suggestion.vetoes),
                    flags=list(suggestion.flags),
                    citation=suggestion.citation,
                    action=decision.action,
                    action_reason=decision.reason,
                )
            )
        return SuggestResponse(suggestions=suggestions)

    @router.post("/pricing/grounded-answer", response_model=GroundedAnswerResponse)
    def pricing_grounded_answer(
        body: GroundedAnswerRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> GroundedAnswerResponse:
        """POST /api/v1/pricing/grounded-answer - GROUNDED supplier-question answer.

        The "never guess, always cite" story (P6 demo): a supplier asks a
        follow-up about a position and Certus answers deterministically (no
        LLM) from the SAME retrieval/classification the pricing engine uses —
        ``retrieve()`` top candidate over the org's vault + ``classify()``
        over the market's curated class tables. Grounded = the top candidate
        clears SIM_HIGH (the D5 fast-path bar); the answer then cites the
        record (source doc, price, unit, GAEB code). Below it — or an empty
        vault — the answer is the honest "kein belegter Preis" line that
        routes to a supplier inquiry instead of a guess.
        """
        tender_date = body.tender_date or _date.today()
        market = get_org_market(org_id, session)
        retrieval = retrieve(
            session,
            org_id,
            PricingQuery(position_text=body.position_text),
            tender_date,
            market=market,
        )
        top = retrieval.candidates[0] if retrieval.candidates else None
        grounded = top is not None and top.hybrid_sim >= SIM_HIGH

        class_out: GroundedClassOut | None = None
        if not retrieval.classify_flagged and retrieval.query_class is not None:
            label = session.scalar(
                select(RegulationClass.label).where(
                    RegulationClass.market == market,
                    RegulationClass.system == retrieval.query_class_system,
                    RegulationClass.code == retrieval.query_class,
                )
            )
            class_out = GroundedClassOut(
                system=retrieval.query_class_system or "",
                code=retrieval.query_class,
                label=label or retrieval.query_class,
            )

        citation_out: GroundedCitationOut | None = None
        if grounded and top is not None:
            record = top.record
            citation_out = GroundedCitationOut(
                record_id=str(record.id),
                source_doc=str((record.provenance or {}).get("doc") or ""),
                gaeb_code=record.gaeb_code,
                unit=record.unit,
                price=_price_str(
                    record.price_valorized
                    if record.price_valorized is not None
                    else record.price_raw
                ),
                date=record.date.isoformat(),
            )

        if grounded and citation_out is not None:
            answer = (
                f"Belegter Preis aus {citation_out.source_doc}: {citation_out.price} "
                f"{citation_out.unit} ({citation_out.gaeb_code})"
            )
            if class_out is not None:
                answer += f" — {class_out.label}"
            answer += "."
        else:
            answer = (
                "Kein belegter Vergleichspreis im Vault — Anfrage an Lieferanten statt Schätzung."
            )

        return GroundedAnswerResponse(
            answer=answer,
            grounded=grounded,
            citation=citation_out,
            class_=class_out,
            confidence=round(top.hybrid_sim, 4) if grounded and top is not None else 0.0,
            market=market,
        )

    @router.post("/pricing/confirm", response_model=FeedbackResponse)
    def pricing_confirm(
        body: ConfirmRequest,
        request: Request,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(auth_guard),
    ) -> FeedbackResponse:
        """POST /api/v1/pricing/confirm - human accept of the suggested price."""
        repo = VaultRepository(session, org_id)
        record = repo.get(body.record_id)
        existing = None
        if record is not None:
            existing = session.scalars(
                select(VaultFeedback).where(
                    VaultFeedback.org_id == uuid.UUID(str(org_id)),
                    VaultFeedback.vault_record_id == record.id,
                    VaultFeedback.action == VaultFeedbackAction.ACCEPTED.value,
                )
            ).first()
        # Snapshot the persisted feedback BEFORE the write-back: both are the
        # same ORM row in one session (identity map), so reading after the
        # write-back would compare the request against itself.
        existing_price_after = existing.price_after if existing is not None else None
        existing_note = existing.note if existing is not None else None
        feedback = _write_back_or_400(
            session, org_id, body.record_id, VaultFeedbackAction.ACCEPTED, body.price, body.note
        )
        reviewer = getattr(user, "email", None) or "anonymous"
        # Idempotency (2-A): a retried confirm (same record, same price, same
        # note) already has its decision audit row - a duplicate submission
        # must never append a second one. A changed price/note IS a new
        # human decision and keeps auditing.
        unchanged = (
            existing is not None
            and existing_price_after == body.price
            and (existing_note or None) == (body.note or None)
        )
        if not unchanged:
            # D11 accept event, paired with the suggestion that cited the
            # record when one exists (original confidence rides along for
            # calibration). It rides the SAME unchanged gate as the audit
            # row, so a repeated confirm never duplicates events either;
            # the price refinement of a re-confirm is durably captured by
            # the in-place VaultFeedback update the event's payload links
            # to (unique (record, action) upsert).
            if record is not None:
                _record_feedback_event(
                    session,
                    org_id,
                    record=record,
                    action=VaultFeedbackAction.ACCEPTED,
                    price=body.price,
                    note=body.note,
                    feedback=feedback,
                )
            position_text = record.position_text if record is not None else "unknown"
            provenance_doc = (record.provenance or {}).get("doc") if record is not None else None
            _append_pricing_audit(
                request,
                org_id,
                task_id="pricing-engine",
                summary=(
                    f"{reviewer} accepted record {body.record_id} at price {_price_str(body.price)} "
                    f"(action=accepted, position={position_text!r}, doc={provenance_doc})"
                ),
                event=AuditEvent.DECISION,
                session=session,
            )
        return FeedbackResponse(ok=True, feedback_id=str(feedback.id))

    @router.post("/pricing/correct", response_model=FeedbackResponse)
    def pricing_correct(
        body: CorrectRequest,
        request: Request,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(auth_guard),
    ) -> FeedbackResponse:
        """POST /api/v1/pricing/correct - human correction, re-valorized."""
        if body.corrected_price <= 0:
            raise HTTPException(
                status_code=400,
                detail="Korrigierter Preis muss positiv sein.",
            )
        feedback = _write_back_or_400(
            session,
            org_id,
            body.record_id,
            VaultFeedbackAction.CORRECTED,
            body.corrected_price,
            body.note,
        )
        record = VaultRepository(session, org_id).get(body.record_id)
        if record is not None:
            # D11 edit event: the corrected price + note, paired with the
            # suggestion that cited the record when one exists. Every
            # correction is a new human decision (mirrors the HUMAN_OVERRIDE
            # audit row this endpoint appends per request).
            _record_feedback_event(
                session,
                org_id,
                record=record,
                action=VaultFeedbackAction.CORRECTED,
                price=body.corrected_price,
                note=body.note,
                feedback=feedback,
            )
        reviewer = getattr(user, "email", None) or "anonymous"
        summary = (
            f"{reviewer} corrected record {body.record_id} from price "
            f"{_price_str(feedback.price_before)} to {_price_str(body.corrected_price)} "
            f"(action=corrected)"
        )
        if body.note:
            summary += f", note: {body.note}"
        _append_pricing_audit(
            request,
            org_id,
            task_id="pricing-engine",
            summary=summary,
            event=AuditEvent.HUMAN_OVERRIDE,
            session=session,
        )
        return FeedbackResponse(ok=True, feedback_id=str(feedback.id))

    @router.post("/pricing/rfq", response_model=RfqResponse)
    def pricing_rfq(
        body: RfqRequest,
        request: Request,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(auth_guard),
    ) -> RfqResponse:
        """POST /api/v1/pricing/rfq - turn a flagged suggestion into a draft PriceRequest.

        Uses the T04 constructor (``create_price_request``) so the draft is the
        SAME object the dispatch flow produces (token, DRAFT, 30-day deadline);
        it is persisted org-scoped on the pricing-RFQ pipeline's state_data, so
        GET /api/v1/outreach lists it as "Entwurf" and the user completes it in
        the Preisanfragen screen. HARD GATE: nothing is sent here - dispatching
        stays in the existing outreach flow. With ``supplier_id`` the request is
        pre-assigned (unknown supplier => 404, uncontactable => 400); without,
        it stays UNASSIGNED (supplier_id "unassigned" in the contract, null in
        the response).
        """
        _ensure_org(session, org_id)
        # Idempotency: an existing DRAFT for the same position text is
        # returned as-is instead of piling up duplicates on a double-click.
        subject, body_preview = _rfq_texts(body)
        existing_draft = next(
            (
                r
                for r in _rfq_pipeline_requests(session, org_id)
                if str(r.get("status", "")).lower() == "draft" and r.get("subject") == subject
            ),
            None,
        )
        if existing_draft is not None:
            supplier = existing_draft.get("supplier_id")
            return RfqResponse(
                request_id=str(existing_draft.get("request_id", "")),
                state="draft",
                supplier_id=None if supplier == _RFQ_UNASSIGNED_SUPPLIER else supplier,
            )
        package = _rfq_package(body)
        if body.supplier_id is not None:
            row = session.scalar(
                select(SupplierRow).where(
                    SupplierRow.org_id == uuid.UUID(str(org_id)),
                    SupplierRow.id == body.supplier_id,
                )
            )
            if row is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"Lieferant {body.supplier_id!r} nicht gefunden",
                )
            try:
                rfq = create_price_request(
                    tender_id=_RFQ_PIPELINE_ID,
                    package=package,
                    supplier=SupplierContract.model_validate(row.data),
                    subject=subject,
                    body_preview=body_preview,
                    disclosed_positions=[],
                )
            except PriceRequestError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        else:
            # Unassigned draft: the T04 constructor requires a contactable
            # recipient, so mirror its DRAFT shape directly (token/status/
            # channel defaults, 30-day deadline) without inventing one.
            now = utc_now()
            rfq = PriceRequest(
                tender_id=_RFQ_PIPELINE_ID,
                package_id=package.package_id,
                supplier_id=_RFQ_UNASSIGNED_SUPPLIER,
                created_at=now,
                due_at=now + timedelta(days=DEFAULT_TOKEN_TTL_DAYS),
                subject=subject,
                body_preview=body_preview,
                disclosed_positions=[],
            )
        _persist_rfq_draft(session, org_id, rfq)
        # Audit rides the SAME transaction (no pre-commit): the draft and
        # its audit entry commit together - no RFQ without its audit trail.
        _append_pricing_audit(
            request,
            org_id,
            task_id="pricing-engine",
            summary=(
                f"RFQ draft created from flagged suggestion "
                f"(position={body.position_text!r}, vetoes={body.vetoes})"
            ),
            event=AuditEvent.DECISION,
            role=AuditRole.WORKER,
            session=session,
        )
        return RfqResponse(
            request_id=rfq.request_id,
            state=rfq.status.value,
            supplier_id=None if body.supplier_id is None else rfq.supplier_id,
        )

    @router.get("/pricing/rfq/drafts", response_model=RfqDraftsResponse)
    def pricing_rfq_drafts(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> RfqDraftsResponse:
        """GET /api/v1/pricing/rfq/drafts - this org's RFQ drafts, newest first.

        Read-only view over the org's pricing-RFQ pipeline state_data (the
        drafts POST /api/v1/pricing/rfq persists). HARD GATE: the drafts are
        listed as "draft" markers only - dispatching stays in the existing
        outreach flow (Preisanfragen screen, manual).
        """
        drafts = _rfq_draft_dicts(session, org_id)
        # ISO-UTC timestamps sort lexicographically (same utc_now writer).
        drafts.sort(key=lambda d: str(d.get("created_at") or ""), reverse=True)
        return RfqDraftsResponse(drafts=[_rfq_draft_out(d) for d in drafts[:_RFQ_DRAFTS_LIMIT]])

    @router.get("/pricing/calibration", response_model=CalibrationResponse)
    def pricing_calibration(
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> CalibrationResponse:
        """GET /api/v1/pricing/calibration - D11 engine calibration report.

        Report-ONLY: this org's observed accept/edit/flag statistics plus the
        ADVISORY recommendation for CERTUS_PRICING_THRESHOLD and the D8
        confirm-count N, next to the constants currently in effect. The API
        never applies a recommendation - applying is an explicit operator
        step (env exports, see scripts/calibrate_engine.py).
        """
        report = calibration_report(session, org_id)
        rec = report.recommendation
        return CalibrationResponse(
            status=report.status,
            org_id=org_id,
            stats=CalibrationStatsOut(
                total_suggestions=report.stats.total_suggestions,
                accepts=report.stats.accepts,
                edits=report.stats.edits,
                flags=report.stats.flags,
                sample_size=report.stats.sample_size,
                accept_rate=report.stats.accept_rate,
                edit_rate=report.stats.edit_rate,
                flag_rate=report.stats.flag_rate,
                mean_confidence_accepted=report.stats.mean_confidence_accepted,
                mean_confidence_edited=report.stats.mean_confidence_edited,
                p25_confidence_accepted=report.stats.p25_confidence_accepted,
                p75_confidence_edited=report.stats.p75_confidence_edited,
                mean_price_deviation=report.stats.mean_price_deviation,
            ),
            recommendation=(
                CalibrationRecommendationOut(
                    threshold=rec.threshold,
                    confirm_count_n=rec.confirm_count_n,
                    rationale=rec.rationale,
                )
                if rec is not None
                else None
            ),
            constants_in_effect={
                "threshold": SCORE_THRESHOLD,
                "w_sim": W_SIM,
                "w_recency": W_RECENCY,
                "confirm_count_n": CONFIRM_COUNT_N,
            },
        )

    return router
