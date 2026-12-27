"""T10: End-to-end pipeline orchestrator (state machine).

Drives the full PRD sentence:

    ingest .ONLV (T01) -> package (T02) -> match suppliers (T03) ->
    dispatch price requests (T04) -> ingest replies (T05) ->
    reconcile/Preisspiegel (T06) -> COMPLIANCE GATE (T07) ->
    human confirmation -> export priced .ONLV (T09)

Hard guarantees:

1. THE GATE IS MANDATORY. ``run_compliance_gate`` calls
   ``compliance.run_rulebook`` BEFORE any export. If the report is
   ``export_blocked`` (any KO) the pipeline HALTS and the T09 exporter is
   never called; the KO violations are surfaced for the human-review layer.
2. EXPORT-TIME VERIFICATION (T08) IS MANDATORY. After T09 serializes, the
   exported XML is re-parsed with T01 and verified (round-trip equivalence
   via ``compare_round_trip`` + price survival to the cent) BEFORE the
   pipeline records EXPORTED or writes any file. A failed verification
   HALTS the pipeline; an unverified or failed export is never reported.
3. HUMAN-IN-THE-LOOP. Export is only reachable from the HUMAN_CONFIRMED
   stage. The orchestrator never exports autonomously.
4. AUDIT TRAIL. Every step appends a LedgerEntry (decision + citation) via
   ``append_entry``.

T07 lives in its own package; this module codes against the
DOCUMENTED interface (``domains/construction/compliance/DESIGN.md`` §2)::

    run_rulebook(plv, *, tender, unpriced_ids=None, preisspiegel=None,
                 quotes=None) -> ComplianceReport

The rulebook callable is injectable (``rulebook_call``) so tests stay
deterministic; the default lazily imports the real module and raises
``ComplianceRulebookUnavailableError`` if it has not landed yet.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from domains.construction.supplier_match import SupplierHistory

from pydantic import BaseModel, Field

from spec.contracts.base import utc_now
from spec.contracts.compliance import ComplianceReport, Violation
from spec.contracts.extraction import ExtractionResult
from spec.contracts.ledger import Event, LedgerEntry, Role, append_entry
from spec.contracts.packaging import TradePackageSet
from spec.contracts.priced import (
    Preisspiegel,
    PreisspiegelCell,
    PricedLV,
    PricedPosition,
    PriceOrigin,
)
from spec.contracts.supplier import (
    PriceRequest,
    Supplier,
    SupplierMatch,
    SupplierQuote,
)
from spec.contracts.tender import Position, StructuredTender

from .errors import (
    ComplianceGateNotRunError,
    ComplianceRulebookUnavailableError,
    ExportBlockedError,
    HumanConfirmationRequiredError,
    PipelineStateError,
    ReplyNotDispatchedError,
)

# ---------------------------------------------------------------------------
# Stage model
# ---------------------------------------------------------------------------


class PipelineStage(str, Enum):
    """The pipeline's legal states (in order)."""

    CREATED = "created"
    INGESTED = "ingested"  # T01
    PACKAGED = "packaged"  # T02
    MATCHED = "matched"  # T03
    DISPATCHED = "dispatched"  # T04
    REPLIES_INGESTED = "replies_ingested"  # T05
    RECONCILED = "reconciled"  # T06
    COMPLIANCE_CHECKED = "compliance_checked"  # T07 gate ran
    HUMAN_CONFIRMED = "human_confirmed"  # human-in-the-loop
    EXPORTED = "exported"  # T09
    HALTED = "halted"  # terminal: gate blocked


# stage -> set of allowed next stages
_TRANSITIONS: dict[PipelineStage, set[PipelineStage]] = {
    PipelineStage.CREATED: {PipelineStage.INGESTED},
    PipelineStage.INGESTED: {PipelineStage.PACKAGED},
    PipelineStage.PACKAGED: {PipelineStage.MATCHED},
    PipelineStage.MATCHED: {PipelineStage.DISPATCHED},
    PipelineStage.DISPATCHED: {PipelineStage.REPLIES_INGESTED},
    PipelineStage.REPLIES_INGESTED: {PipelineStage.RECONCILED},
    PipelineStage.RECONCILED: {PipelineStage.COMPLIANCE_CHECKED, PipelineStage.HALTED},
    PipelineStage.COMPLIANCE_CHECKED: {PipelineStage.HUMAN_CONFIRMED, PipelineStage.HALTED},
    PipelineStage.HUMAN_CONFIRMED: {PipelineStage.EXPORTED, PipelineStage.HALTED},
    PipelineStage.EXPORTED: set(),
    PipelineStage.HALTED: set(),
}


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------


class ReplyInput(BaseModel):
    """One supplier reply: the raw Docling text export for a dispatched request.

    ``model_call`` is optional and allows a per-reply injection; the pipeline
    falls back to its configured default ``model_call`` when absent.
    """

    model_config = {"extra": "forbid"}

    request_id: str = Field(..., min_length=1)
    text_export: str = Field(..., min_length=1)
    model_call: Callable[[str, str], str] | None = None


class PositionOverride(BaseModel):
    """One reviewer-entered manual price override for an LV position (pilot).

    Built by the API layer from the org-scoped ``position_overrides`` rows;
    the pipeline stays a pure-domain object with NO DB session inside, so the
    caller owns fetching the active rows (same split as the vault bridge).

    ``prior_*`` freezes the position's priced state at override creation, so a
    revert can restore positions with no Preisspiegel selection (vault fills,
    estimates) to their real pre-override price. All prior fields are set
    together or none are (a complete baseline or none).
    """

    model_config = {"extra": "forbid"}

    position_number: str = Field(..., min_length=1)
    unit_price: Decimal
    #: Human who typed the price; lands on PricedPosition.reviewed_by.
    reviewed_by: str = Field(..., min_length=1)
    note: str | None = Field(None, max_length=2000)
    # Pre-override baseline (complete or absent).
    prior_unit_price: Decimal | None = None
    prior_origin: str | None = None
    prior_reviewed_by: str | None = None
    prior_note: str | None = None


#: Marker a manually overridden PricedPosition carries in its notes (pilot).
_MANUAL_NOTE_PREFIX = "Manuell überschrieben"

#: Notes-field budget of the frozen PricedPosition contract.
_NOTES_MAX_LEN = 2000


def _manual_override_notes(existing: str | None, note: str | None) -> str | None:
    """Compose one PricedPosition's notes for a manual override (idempotent).

    The manual marker replaces a previous override's marker (detected by the
    ``Manuell überschrieben`` prefix) while the machine notes behind the
    ``" | "`` separator survive, so applying the same override twice yields
    the same notes. ``|`` inside the reviewer note is normalised so the marker
    boundary stays unambiguous; the result stays within the contract's 2000
    characters.
    """
    safe = (note or "").replace("|", "/")
    manual = f"{_MANUAL_NOTE_PREFIX}: {safe}" if safe else _MANUAL_NOTE_PREFIX
    base = existing or ""
    if base.startswith(_MANUAL_NOTE_PREFIX):
        base = base.split(" | ", 1)[1] if " | " in base else ""
    parts = [manual]
    if base:
        parts.append(base)
    return " | ".join(parts)[:_NOTES_MAX_LEN]


def _manual_priced_position(pos: PricedPosition, override: PositionOverride) -> PricedPosition:
    """Rebuild one PricedPosition as origin=MANUAL (typed by the reviewer).

    Quote provenance (source_quote_id/citation) is deliberately dropped: the
    price no longer comes from that quote. The frozen contract asks nothing
    beyond a non-negative price for MANUAL - ``reviewed_by`` travels anyway so
    the audit defence names the human behind every manual price.
    """
    return PricedPosition(
        position_number=pos.position_number,
        kurztext=pos.kurztext,
        quantity=pos.quantity,
        unit=pos.unit,
        item_type=pos.item_type,
        unit_price=override.unit_price.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP),
        origin=PriceOrigin.MANUAL,
        reviewed_by=override.reviewed_by,
        notes=_manual_override_notes(pos.notes, override.note),
    )


def _prior_priced_position(pos: PricedPosition, revert: PositionOverride) -> PricedPosition:
    """Rebuild one PricedPosition from the override's frozen prior baseline.

    Positions with no Preisspiegel selection (vault fills, estimates) revert to
    the priced state the override replaced, so removing an override never
    strands the manual price on the LV. The prior baseline is complete or
    absent (callers only reach here with both price and origin set).
    """
    assert revert.prior_unit_price is not None and revert.prior_origin is not None
    return PricedPosition(
        position_number=pos.position_number,
        kurztext=pos.kurztext,
        quantity=pos.quantity,
        unit=pos.unit,
        item_type=pos.item_type,
        unit_price=revert.prior_unit_price,
        origin=PriceOrigin(revert.prior_origin),
        reviewed_by=revert.prior_reviewed_by,
        notes=revert.prior_note,
    )


def _quote_priced_position(pos: Position, cell: PreisspiegelCell) -> PricedPosition:
    """Rebuild one PricedPosition from its Preisspiegel selection (revert).

    Mirrors ``build_priced_lv`` field-for-field (domains/construction/reconcile/
    priced_lv.py) so a reverted override lands byte-identical to the machine
    proposal.
    """
    # selected only records cells whose unit_price is not None (same
    # narrowing build_priced_lv relies on)
    assert cell.unit_price is not None
    return PricedPosition(
        position_number=pos.position_number,
        kurztext=pos.kurztext,
        quantity=pos.quantity,
        unit=pos.unit,
        item_type=pos.item_type,
        unit_price=cell.unit_price,
        origin=PriceOrigin.SUPPLIER_QUOTE,
        source_quote_id=cell.quote_id,
        source_supplier_id=cell.supplier_id,
        citation=cell.citation,
        confidence=cell.confidence,
        notes=cell.remark,
    )


def _bounded_number_spill(label: str, numbers: Sequence[str], *, cap: int = 50) -> str:
    """Bounded position-number spill for the ledger (FINDING E discipline).

    Keeps a DECISION record's decisions list within budget on 2500-position
    tenders: at most ``cap`` numbers, then a tail marker.
    """
    spill = ", ".join(numbers[:cap])
    if len(numbers) > cap:
        spill += f", ...{len(numbers) - cap} more"
    return f"{label}: {spill or '-'}"


@dataclass
class Pipeline:
    """One pipeline execution; every step is a state transition."""

    pipeline_id: str
    ledger_path: Path
    stage: PipelineStage = PipelineStage.CREATED
    rulebook_call: Callable[..., object] | None = None
    model_call: Callable[[str, str], str] | None = None
    #: Owning org id, stamped onto every LedgerEntry (reliability 2026-12-20).
    #: The JSONL ledger is one global file; the audit mirror needs the org to
    #: attribute lines to the right tenant instead of the acting request's
    #: org (cross-tenant audit contamination). None keeps legacy behavior for
    #: tests/sims that construct a Pipeline without an org context.
    org_id: str | None = None
    #: Optional DB-backed audit writer. When set, ``_append`` routes every
    #: LedgerEntry to it instead of the file-based ``append_entry``. Used by the
    #: persistence layer so reloaded pipelines write straight to the ledger
    #: table (per-tenant, append-only). Backward compatible: unset -> file.
    audit_sink: Callable[[LedgerEntry], None] | None = None
    #: Tenant market (P1c: "at" | "de") resolved by the app layer from the
    #: org record. Selects which market's rulebook applies at the T07 gate
    #: (e.g. the German disposal rules R15-R18 run for "de" only). Default
    #: "at" keeps every existing pipeline on the Austrian path.
    market: str = "at"

    # artifacts
    tender: StructuredTender | None = None
    package_set: TradePackageSet | None = None
    matches: list[list[SupplierMatch]] = field(default_factory=list)
    suppliers: list[Supplier] = field(default_factory=list)
    requests: list[PriceRequest] = field(default_factory=list)
    outbox: object | None = None
    extractions: list[ExtractionResult] = field(default_factory=list)
    quotes: list[SupplierQuote] = field(default_factory=list)
    preisspiegel: Preisspiegel | None = None
    priced_lv: PricedLV | None = None
    unpriced_ids: list[str] = field(default_factory=list)
    report: ComplianceReport | None = None
    export_xml: str | None = None
    export_report: ComplianceReport | None = None
    export_violations: list[Violation] = field(default_factory=list)

    agent_id: str = "forge"
    model: str = "certus-pipeline-v0"

    # -- state machine -----------------------------------------------------

    def _transition(self, to: PipelineStage) -> None:
        if to not in _TRANSITIONS[self.stage]:
            raise PipelineStateError(f"illegal transition {self.stage.value} -> {to.value}")
        self.stage = to

    # -- audit ---------------------------------------------------------------

    def _append(
        self,
        event: Event,
        summary: str,
        *,
        decisions: list[str] | None = None,
        artifacts: list[str] | None = None,
        citations: list[str] | None = None,
    ) -> None:
        entry = LedgerEntry(
            task_id="T10",
            agent_id=self.agent_id,
            model=self.model,
            role=Role.WORKER,
            event=event,
            summary=summary,
            decisions=decisions or [],
            artifacts=artifacts or [],
            citations=citations or [],
            org_id=self.org_id,
        )
        if self.audit_sink is not None:
            self.audit_sink(entry)
        else:
            append_entry(self.ledger_path, entry)

    # -- T01 ingest -----------------------------------------------------------

    def ingest(
        self,
        source: str | Path,
        *,
        source_document_id: str | None = None,
    ) -> StructuredTender:
        """T01: parse the .ONLV (text or path) into a StructuredTender."""
        if self.stage is not PipelineStage.CREATED:
            raise PipelineStateError(f"ingest only from CREATED, current: {self.stage.value}")
        from domains.construction.parser_onlv import parse_onlv

        result = parse_onlv(source, source_document_id=source_document_id)
        self.tender = result.tender
        self._transition(PipelineStage.INGESTED)
        self._append(
            Event.PROGRESS,
            f"T01 ingest: parsed {self.tender.tender_id!r} "
            f"({len(self.tender.positions)} positions) from "
            f"{self.tender.source_document_id!r}",
            decisions=[f"tender {self.tender.tender_id}: {self.tender.title}"],
            artifacts=[self.tender.source_document_id],
            citations=["domains/construction/parser_onlv/__init__.py"],
        )
        return self.tender

    # -- T02 package -----------------------------------------------------------

    def package(self) -> TradePackageSet:
        """T02: group positions into TradePackages (full coverage invariant)."""
        self._require_stage(PipelineStage.INGESTED, "package")
        from domains.construction.packaging import package_trade_positions

        assert self.tender is not None, "invariant: ingest() ran before package()"
        self.package_set = package_trade_positions(self.tender)
        if self.package_set.unassigned:
            # FINDING E (fixed, T02 sibling): never embed the FULL unassigned
            # list in the bounded summary (same overflow class as the T07 gate
            # at scale). Summarise the count; spill up to 50 numbers + a
            # tail-marker into decisions.
            unassigned = self.package_set.unassigned
            spill = ", ".join(unassigned[:50])
            if len(unassigned) > 50:
                spill += f", ...{len(unassigned) - 50} more"
            self._append(
                Event.PROGRESS,
                f"T02 package: {len(self.package_set.packages)} packages, "
                f"{len(unassigned)} unassigned positions",
                decisions=[
                    (
                        "partition invariant satisfied: every position in exactly "
                        "one package or explicitly unassigned; unassigned positions "
                        "are never dispatched (surfaced to the reviewer)"
                    ),
                    f"unassigned position numbers: {spill}",
                ],
                citations=["domains/construction/packaging/__init__.py"],
            )
        else:
            self._append(
                Event.PROGRESS,
                f"T02 package: {len(self.package_set.packages)} packages "
                f"covering all {len(self.tender.positions)} positions",
                decisions=[
                    (
                        "partition invariant satisfied: every position in exactly "
                        "one package or explicitly unassigned"
                    )
                ],
                citations=["domains/construction/packaging/__init__.py"],
            )
        self._transition(PipelineStage.PACKAGED)
        return self.package_set

    # -- T03 match ---------------------------------------------------------------

    def match(
        self,
        suppliers: Sequence[Supplier],
        history: dict[str, SupplierHistory] | None = None,
    ) -> list[list[SupplierMatch]]:
        """T03: rank suppliers for every package."""
        self._require_stage(PipelineStage.PACKAGED, "match")
        from domains.construction.supplier_match import rank_suppliers_for_package_set

        assert self.package_set is not None, "invariant: package() ran before match()"
        self.suppliers = list(suppliers)
        self.matches = rank_suppliers_for_package_set(
            self.package_set, list(suppliers), history=history
        )
        n_match = sum(len(m) for m in self.matches)
        self._append(
            Event.PROGRESS,
            f"T03 match: ranked suppliers for {len(self.package_set.packages)} "
            f"packages, {n_match} matches",
            decisions=[
                (
                    "only active, contactable suppliers are candidates; every match "
                    "carries a score and reasons"
                )
            ],
            citations=["domains/construction/supplier_match/__init__.py"],
        )
        self._transition(PipelineStage.MATCHED)
        return self.matches

    # -- T04 dispatch -------------------------------------------------------------

    def dispatch(
        self,
        suppliers: Sequence[Supplier],
        *,
        sent_at: datetime | None = None,
    ) -> list[PriceRequest]:
        """T04: build tokenized PriceRequests and dispatch them (DRAFT -> SENT)."""
        self._require_stage(PipelineStage.MATCHED, "dispatch")
        from domains.construction.outreach import (
            Outbox,
            OutboxEntry,
            build_price_requests_for_package,
            dispatch_request,
        )

        assert self.tender is not None, "invariant: ingest() ran before dispatch()"
        assert self.package_set is not None, "invariant: package() ran before dispatch()"

        sent_at = sent_at or utc_now()
        built: list[PriceRequest] = []
        for package, package_matches in zip(self.package_set.packages, self.matches, strict=True):
            built.extend(
                build_price_requests_for_package(
                    package=package,
                    matches=package_matches,
                    suppliers=list(suppliers),
                    tender_id=self.tender.tender_id,
                    tender_title=self.tender.title,
                    # Disclose the package's own positions. The adapter's
                    # default is an EMPTY disclosure (create_price_request),
                    # which would ground nothing in T05 - so the orchestrator
                    # always discloses explicitly.
                    disclosed_positions=package.position_numbers,
                )
            )
        self.requests = built
        outbox = Outbox()
        for request in self.requests:
            entry = OutboxEntry(
                request=request,
                rendered_subject=request.subject or "",
                rendered_body=request.body_preview or "",
            )
            outbox.add(entry)
            dispatch_request(outbox, request.request_id, sent_at=sent_at)
        self.outbox = outbox

        self._append(
            Event.PROGRESS,
            f"T04 dispatch: {len(self.requests)} tokenized price requests sent "
            f"at {sent_at.isoformat()}",
            decisions=[
                (
                    "one request per contactable matched supplier per package; "
                    "each carries a 32+ char token (supplier.py TOKEN_MIN_LEN)"
                )
            ],
            artifacts=[r.request_id for r in self.requests],
            citations=["domains/construction/outreach/__init__.py"],
        )
        self._transition(PipelineStage.DISPATCHED)
        return self.requests

    # -- T05 replies ------------------------------------------------------------------

    def ingest_replies(
        self,
        replies: Sequence[ReplyInput],
    ) -> list[SupplierQuote]:
        """T05: ingest one Docling text export per dispatched request.

        ``ingest_reply`` is wired into the flow here: each reply's request is
        resolved from the dispatched set (unknown requests are rejected) and
        the deterministic extractor is driven with the injected model_call.
        """
        self._require_stage(PipelineStage.DISPATCHED, "ingest_replies")
        from domains.construction.response_ingest import ingest_reply

        assert self.tender is not None, "invariant: ingest() ran before ingest_replies()"

        requests_by_id = {r.request_id: r for r in self.requests}
        self.quotes = []
        self.extractions = []
        for reply in replies:
            request = requests_by_id.get(reply.request_id)
            if request is None:
                raise ReplyNotDispatchedError(
                    f"reply for request {reply.request_id!r} but no such request was dispatched"
                )
            model_call = reply.model_call or self.model_call
            if model_call is None:
                raise PipelineStateError(
                    f"ingest_replies requires a model_call for request "
                    f"{reply.request_id!r} (none configured)"
                )
            extraction, quote = ingest_reply(
                reply.text_export,
                lv_positions=self.tender.positions,
                request=request,
                model_call=model_call,
            )
            self.quotes.append(quote)
            self.extractions.append(extraction)

        n_grounded = sum(len(q.grounded_lines) for q in self.quotes)
        n_ungrounded = sum(len(e.ungrounded()) for e in self.extractions)
        self._append(
            Event.PROGRESS,
            f"T05 replies: ingested {len(self.quotes)} replies "
            f"({n_grounded} grounded lines, {n_ungrounded} ungrounded rows)",
            decisions=[
                (
                    "ingest_reply verifies token, source consistency, citation "
                    "anchors and LV position existence; unmappable rows are "
                    "UNGROUNDED, never dropped, never coerced"
                )
            ],
            artifacts=[q.quote_id for q in self.quotes],
            citations=["domains/construction/response_ingest/__init__.py"],
        )
        self._transition(PipelineStage.REPLIES_INGESTED)
        return self.quotes

    # -- T06 reconcile ----------------------------------------------------------------

    def reconcile(self) -> tuple[PricedLV, list[str]]:
        """T06: quotes -> Preisspiegel -> PricedLV (+ unpriced_ids)."""
        self._require_stage(PipelineStage.REPLIES_INGESTED, "reconcile")
        from domains.construction.reconcile import (
            build_preisspiegel,
            build_priced_lv,
        )

        assert self.tender is not None, "invariant: ingest() ran before reconcile()"
        assert self.package_set is not None, "invariant: package() ran before reconcile()"

        self.preisspiegel = build_preisspiegel(
            self.tender,
            self.quotes,
            tender_id=self.tender.tender_id,
            package_ids=[p.package_id for p in self.package_set.packages],
        )
        self.priced_lv, self.unpriced_ids = build_priced_lv(
            self.tender,
            self.preisspiegel,
            source_document_id=self.tender.source_document_id,
        )
        self._append(
            Event.PROGRESS,
            f"T06 reconcile: Preisspiegel coverage "
            f"{self.preisspiegel.coverage:.2f}, PricedLV "
            f"{len(self.priced_lv.positions)} priced positions, "
            f"{len(self.unpriced_ids)} unpriced "
            f"({len(self.preisspiegel.gaps)} gaps)",
            decisions=[
                (
                    "only grounded quote lines enter the Preisspiegel; the "
                    "cheapest grounded offer is the machine proposal per position"
                )
            ],
            artifacts=[self.preisspiegel.preisspiegel_id, self.priced_lv.priced_lv_id],
            citations=["domains/construction/reconcile/__init__.py"],
        )
        self._transition(PipelineStage.RECONCILED)
        return self.priced_lv, self.unpriced_ids

    # -- vault bridge ---------------------------------------------------------------

    def apply_vault_fills(self, fills: list[PricedPosition]) -> list[str]:
        """Apply user-confirmed vault fills (HISTORICAL) to the PricedLV.

        Only legal in RECONCILED. Every fill must target a still-unpriced
        position whose LV unit matches the fill's unit; all fills are
        validated BEFORE any mutation. Fills are appended to
        ``priced_lv.positions`` and removed from ``unpriced_ids``; one
        DECISION ledger entry records the bridge. The stage does NOT
        transition: the T07 compliance gate re-runs on the filled LV.
        """
        self._require_stage(PipelineStage.RECONCILED, "apply_vault_fills")
        assert self.tender is not None, "invariant: ingest() ran before apply_vault_fills()"
        assert self.priced_lv is not None, "invariant: reconcile() ran before apply_vault_fills()"
        if not fills:
            return []
        lv_units = {pos.position_number: pos.unit for pos in self.tender.positions}
        seen: set[str] = set()
        for fill in fills:
            if fill.position_number not in self.unpriced_ids:
                raise ValueError(f"vault fill for already-priced position {fill.position_number}")
            if fill.position_number in seen:
                raise ValueError(f"duplicate vault fill for position {fill.position_number}")
            seen.add(fill.position_number)
            lv_unit = lv_units.get(fill.position_number)
            if lv_unit is None or lv_unit.lower() != fill.unit.lower():
                raise ValueError(
                    f"vault fill unit {fill.unit!r} does not match LV unit "
                    f"{lv_unit!r} for position {fill.position_number}"
                )
        filled = [fill.position_number for fill in fills]
        # Reassignment (not in-place append) so PricedLV re-validates: the
        # frozen contract rejects duplicate priced positions.
        self.priced_lv.positions = [*self.priced_lv.positions, *fills]
        for number in filled:
            self.unpriced_ids.remove(number)
        reviewed_by = fills[0].reviewed_by
        self._append(
            Event.DECISION,
            f"vault bridge: {len(filled)} unpriced positions filled from confirmed "
            f"vault records (HISTORICAL, reviewed_by={reviewed_by})",
            decisions=[
                (
                    "confirmed vault prices enter as HISTORICAL with reviewed_by; "
                    "unconfirmed vault records are never used"
                )
            ],
            citations=["domains/construction/pricing_agent/bridge.py"],
        )
        return filled

    # -- pilot: manual price overrides ------------------------------------------------

    def apply_position_overrides(
        self,
        overrides: list[PositionOverride],
        reverts: list[PositionOverride] | None = None,
    ) -> list[str]:
        """Apply reviewer manual price overrides to the PricedLV (pilot).

        Only legal in RECONCILED (same posture as ``apply_vault_fills``).
        Overrides target PRICED positions: each active override whose position
        is priced rebuilds that position with the manual unit_price,
        origin=MANUAL and reviewed_by=override.reviewed_by, plus a
        "Manuell überschrieben" note. A MANUAL position whose override is no
        longer active REVERTS to its quote-derived Preisspiegel selection, so
        a deleted override rolls back on the next apply/reconcile; a MANUAL
        position whose revert instruction (``reverts``) carries a frozen
        prior baseline (vault fills, estimates) reverts to that baseline; a
        MANUAL position with neither keeps its current price. Overrides
        targeting still-unpriced or unknown positions are skipped - they
        apply once a later reconciliation prices the position. All overrides
        are validated BEFORE any mutation and applying twice yields the same
        PricedLV (idempotent). One DECISION ledger entry records the step.
        The stage does NOT transition: the T07 compliance gate re-runs on
        the modified LV.
        """
        self._require_stage(PipelineStage.RECONCILED, "apply_position_overrides")
        assert self.tender is not None, "invariant: ingest() ran before apply_position_overrides()"
        assert self.priced_lv is not None, (
            "invariant: reconcile() ran before apply_position_overrides()"
        )
        assert self.preisspiegel is not None, (
            "invariant: reconcile() ran before apply_position_overrides()"
        )
        if not overrides and not any(
            pos.origin is PriceOrigin.MANUAL for pos in self.priced_lv.positions
        ):
            return []
        seen: set[str] = set()
        for pending in overrides:
            if pending.unit_price <= 0:
                raise ValueError(
                    f"manual override price for position {pending.position_number} must be positive"
                )
            if pending.position_number in seen:
                raise ValueError(
                    f"duplicate manual override for position {pending.position_number}"
                )
            seen.add(pending.position_number)

        active = {override.position_number: override for override in overrides}
        revert_map = {r.position_number: r for r in (reverts or [])}
        # The quote-derived baseline a revert restores: the Preisspiegel's
        # selected cell per position (same selection logic build_priced_lv
        # uses when it first prices the LV).
        selected: dict[str, PreisspiegelCell] = {}
        for row in self.preisspiegel.rows:
            if row.selected_supplier_id:
                cell = next(
                    (c for c in row.cells if c.supplier_id == row.selected_supplier_id), None
                )
                if cell is not None and cell.unit_price is not None:
                    selected[row.position_number] = cell

        applied: list[str] = []
        reverted: list[str] = []
        positions: list[PricedPosition] = []
        for pos in self.priced_lv.positions:
            override = active.get(pos.position_number)
            if override is not None:
                positions.append(_manual_priced_position(pos, override))
                applied.append(pos.position_number)
                continue
            if pos.origin is PriceOrigin.MANUAL:
                cell = selected.get(pos.position_number)
                tender_pos = self.tender.by_number(pos.position_number)
                if cell is not None and tender_pos is not None:
                    positions.append(_quote_priced_position(tender_pos, cell))
                    reverted.append(pos.position_number)
                    continue
                # No live quote selection (e.g. the position was a vault
                # fill): revert from the override's frozen prior baseline.
                revert = revert_map.get(pos.position_number)
                if (
                    revert is not None
                    and revert.prior_unit_price is not None
                    and revert.prior_origin is not None
                ):
                    positions.append(_prior_priced_position(pos, revert))
                    reverted.append(pos.position_number)
                    continue
            positions.append(pos)
        if not applied and not reverted:
            return []
        # Reassignment (not in-place mutation) so PricedLV re-validates: the
        # frozen contract rejects duplicate priced positions. Every sum
        # (nettosumme/bruttosumme/...) is a COMPUTED property derived from
        # positions, so the revalidation recomputes them - nothing is
        # hand-recomputed here.
        self.priced_lv.positions = positions
        reviewers = ", ".join(sorted({o.reviewed_by for o in overrides})) or "n/a"
        self._append(
            Event.DECISION,
            f"manual overrides: {len(applied)} position(s) overridden "
            f"(reviewed_by={reviewers}), {len(reverted)} reverted to the "
            "pre-override price",
            decisions=[
                (
                    "a manual override enters as origin=MANUAL with reviewed_by; "
                    "the frozen contract trusts it, the audit trail logs it, and "
                    "overrides survive every re-reconciliation"
                ),
                _bounded_number_spill("overridden positions", applied),
                _bounded_number_spill("reverted positions", reverted),
            ],
            citations=[
                "spec/contracts/priced.py",
                "app/api/routes_positions.py",
            ],
        )
        return applied

    # -- T07 compliance gate ---------------------------------------------------------------

    def run_compliance_gate(self) -> ComplianceReport:
        """T07: run the rulebook BEFORE export; halt the pipeline on any KO.

        Returns the ComplianceReport. On a blocked report the pipeline enters
        the terminal HALTED stage and the T09 exporter can never run.
        """
        self._require_stage(PipelineStage.RECONCILED, "run_compliance_gate")
        rulebook = self.rulebook_call or self._default_rulebook()
        self.report = cast(
            ComplianceReport,
            rulebook(
                self.priced_lv,
                tender=self.tender,
                unpriced_ids=self.unpriced_ids,
                preisspiegel=self.preisspiegel,
                quotes=self.quotes,
                market=self.market,
            ),
        )
        blocked = bool(self.report.export_blocked)
        summary = self.report.summary() if hasattr(self.report, "summary") else {}
        ko = (
            [v.violation_id for v in self.report.ko_violations]
            if hasattr(self.report, "ko_violations")
            else []
        )
        if blocked:
            # FINDING E (fixed): keep the audit summary within
            # LedgerEntry.summary's 8000-char budget. Embedding the full
            # violation-ID list (36 chars each, new_id('vio')) crashed the
            # pipeline's OWN audit append on tenders with ~200+ KOs.
            # Summarise counts per rule code in the summary; spill a BOUNDED
            # prefix of the ID list into an unbounded decisions record.
            counts: dict[str, int] = {}
            for v in self.report.ko_violations:
                counts[v.code] = counts.get(v.code, 0) + 1
            count_summary = ", ".join(f"{code}x{n}" for code, n in sorted(counts.items()))
            ids_spill = ", ".join(ko[:200])
            if len(ko) > 200:
                ids_spill += f", ...{len(ko) - 200} more"
            self._append(
                Event.DECISION,
                f"T07 compliance gate: HALTED with {len(ko)} KO violation(s) "
                f"({count_summary}) - export is refused; surfaced to the "
                "human-review layer",
                decisions=[
                    (
                        "a single KO blocks export; KO cannot be acknowledged away "
                        "(spec/contracts/compliance.py)"
                    ),
                    f"KO violation IDs: {ids_spill}",
                ],
                citations=["domains/construction/compliance/DESIGN.md:2"],
            )
            self._transition(PipelineStage.HALTED)
        else:
            self._append(
                Event.PROGRESS,
                f"T07 compliance gate: passed ({summary})",
                decisions=["rules_run records every evaluated rule, pass or fail"],
                citations=["domains/construction/compliance/DESIGN.md:4"],
            )
            self._transition(PipelineStage.COMPLIANCE_CHECKED)
        return self.report

    # -- human-in-the-loop ------------------------------------------------------------------

    def confirm_human(self, reviewer: str) -> None:
        """Require explicit human confirmation before export.

        Records the reviewer on the PricedLV (approved_by/approved_at) and
        moves the pipeline to HUMAN_CONFIRMED. Never called by code paths
        other than a human review action.
        """
        self._require_stage(PipelineStage.COMPLIANCE_CHECKED, "confirm_human")
        assert self.priced_lv is not None, "invariant: reconcile() ran before confirm_human()"
        self.priced_lv.approved_by = reviewer
        self.priced_lv.approved_at = utc_now()
        self._append(
            Event.REVIEW_PASSED,
            f"human confirmation: {reviewer!r} released the PricedLV for export",
            decisions=[
                (
                    "export never happens autonomously; the human confirmation is "
                    "the liability safeguard (PRD 4.13/4.14)"
                )
            ],
            citations=["spec/contracts/priced.py"],
        )
        self._transition(PipelineStage.HUMAN_CONFIRMED)

    # -- T09 export ----------------------------------------------------------------------------

    def export(self, source: str | Path | None = None) -> str:
        """T09: export the priced .ONLV, verified by T08 before EXPORTED.

        Only reachable from HUMAN_CONFIRMED (or again from EXPORTED): the T07
        gate ran and passed AND a human confirmed. The exported XML is then re-parsed with the T01
        parser and checked before anything is written or the pipeline records
        EXPORTED:

        - ``compare_round_trip`` (R8) proves structural equivalence.
        - the price-survival check proves every PricedLV price survives to
          the cent (code ``ROUNDTRIP_PARSE``).

        A failed verification HALTS the pipeline and raises
        ``ExportBlockedError``; the output is discarded and the violations
        are surfaced on ``self.export_report`` / ``self.export_violations``
        for the human-review layer.
        """
        # An exported tender keeps its confirmation: the person may download the
        # same release again, or in the second format. It is verified again.
        already_exported = self.stage is PipelineStage.EXPORTED
        if self.stage is not PipelineStage.HUMAN_CONFIRMED and not already_exported:
            if self.report is None:
                raise ComplianceGateNotRunError("export refused: the compliance gate has not run")
            if self.stage is PipelineStage.HALTED:
                raise ExportBlockedError(
                    f"export refused: compliance gate HALTED with "
                    f"{len(self.report.ko_violations)} KO violation(s) - "
                    "the T09 exporter is never called in this state"
                )
            raise HumanConfirmationRequiredError(
                "export refused: explicit human confirmation is required "
                f"(stage {self.stage.value})"
            )
        assert self.tender is not None, "invariant: ingest() ran before export()"
        assert self.priced_lv is not None, "invariant: reconcile() ran before export()"
        assert self.report is not None, "invariant: run_compliance_gate() ran before export()"
        if bool(self.report.export_blocked):
            raise ExportBlockedError("export refused: ComplianceReport.export_blocked is True")
        from domains.construction.export_onlv import export_onlv, verify_export

        xml = export_onlv(self.tender, priced_lv=self.priced_lv)
        self.export_violations = verify_export(xml, self.tender, self.priced_lv)
        self.export_report = ComplianceReport(
            tender_id=self.tender.tender_id,
            subject_id=self.tender.tender_id,
            subject_type="onlv_export",
            validator_version="t08-1.0",
            rules_run=["R8"],
            violations=self.export_violations,
        )
        try:
            self.export_report.assert_exportable()
        except ValueError as exc:
            # FINDING E (fixed, T08 sibling): dedupe the violation-code list
            # so a systematically failing export (thousands of R8 violations
            # on a 2500-position tender) can never overflow
            # LedgerEntry.summary's 8000-char cap while writing its own audit
            # trail. Distinct rule codes are bounded (<= 14).
            codes = ", ".join(sorted({v.code for v in self.export_violations}))
            self._append(
                Event.DECISION,
                "T08 export verification: HALTED - round-trip or price "
                f"survival failed ({len(self.export_violations)} KO "
                f"violation(s) {codes}); the exported file is discarded and "
                "the violations are surfaced to the human-review layer",
                decisions=[
                    (
                        "a round-trip mismatch or a price that does not survive "
                        "to the cent is a KO in RuleDomain.ROUNDTRIP; the "
                        "pipeline never records EXPORTED on a failed verification"
                    )
                ],
                citations=[
                    "domains/construction/export_onlv/verify.py",
                    "domains/construction/compliance/DESIGN.md:6",
                ],
            )
            if not already_exported:
                self._transition(PipelineStage.HALTED)
            raise ExportBlockedError(str(exc)) from exc
        if source is not None:
            export_onlv(
                self.tender,
                priced_lv=self.priced_lv,
                source=source,
                export_report=self.export_report,
            )
        self.export_xml = xml
        self._append(
            Event.DECISION,
            f"T09 export: priced .ONLV written "
            f"({len(self.export_xml)} bytes XML); T08 verification passed "
            "(round-trip equivalent, prices to the cent)",
            decisions=[
                (
                    "gate passed (zero KO) and human confirmed before export; "
                    "T07 gate is applied by the orchestrator, never by the "
                    "exporter; T08 re-parsed the output and proved it before "
                    "the pipeline recorded EXPORTED"
                )
            ],
            citations=["domains/construction/export_onlv/__init__.py"],
        )
        if not already_exported:
            self._transition(PipelineStage.EXPORTED)
        return self.export_xml

    # -- helpers ------------------------------------------------------------------------------

    def _require_stage(self, required: PipelineStage, step: str) -> None:
        if self.stage is not required:
            raise PipelineStateError(
                f"{step} requires stage {required.value}, current: {self.stage.value}"
            )

    @staticmethod
    def _default_rulebook() -> Callable[..., object]:
        try:
            from domains.construction.compliance import run_rulebook
        except (ImportError, AttributeError) as exc:
            raise ComplianceRulebookUnavailableError(
                "compliance.run_rulebook is not available yet; T07 is "
                "implemented in parallel. T10 codes against the documented "
                "interface in domains/construction/compliance/DESIGN.md section "
                "2 and refuses to export until the rulebook lands."
            ) from exc
        return run_rulebook
