"""Position-level review API (pilot): manual price overrides + per-position comments.

    from app.api.routes_positions import create_positions_router
    app.include_router(create_positions_router(store=store, persist_run_update=_persist_run_update))

Pilot feedback surface: the review flow must allow overriding the price of
ANY LV position (not just vault-record corrections via POST /pricing/correct)
and leaving per-position comments.

Wiring contract (create_app, mirrors the ``create_import_router`` pattern):

- ``store`` is the SAME in-memory pipeline surface the upload route fills
  (``pipeline_id -> (Pipeline, org_id, run_row_id)``). The review flow keys
  on ``tender_id == pipeline_id``, so the path parameter is the pipeline id.
- ``persist_run_update`` is the upload route's durable-snapshot closure: after
  an override applies, the modified PricedLV snapshot lands in
  ``pipelines.state_data`` (core/persistence/pipeline_store.snapshot_state),
  so the change DURABLY persists across requests and process restarts.

After-fills hook (one line, vault-fills endpoint, mounted with this router):
right after ``applied = pipeline.apply_vault_fills(fills)`` add
``pipeline.apply_position_overrides(_active_overrides(session, org_id, tender_uuid))``
so overrides re-apply after every vault-fill batch, exactly like they do
after every reconciliation.

Semantics:

- Overrides are durable rows keyed by the tender UUID (``pipelines.tender_id``),
  so they SURVIVE re-reconciliation: a rebuilt PricedLV gets the active
  overrides re-applied (``Pipeline.apply_position_overrides``), and applying
  twice yields the same PricedLV (idempotent).
- The override POST applies immediately (RECONCILED-only, like vault fills:
  the T07 gate re-runs on the modified LV), so the stored PricedLV reflects
  the manual price at once.
- DELETE only removes the row (audited as DECISION): the NEXT apply or
  reconciliation reverts the position to its quote-derived price.
- Reviewer/comment identity is ALWAYS the acting session user's email (H2:
  a client-supplied body identity is never trusted), never the request body.
- Every write appends an org-scoped AuditLog row on the request transaction
  and a D11 PricingEvent edit trail (unpaired path, mirroring
  ``_record_feedback_event`` in routes_pricing.py) so overrides feed the
  calibration trail.
"""

from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from core.orchestration import Pipeline, PipelineStage, PositionOverride
from core.orchestration.errors import PipelineStateError
from db.models import AuditLog, Organization, PipelineRun
from db.models.data_strategy_events import PricingEvent
from db.models.enums import AuditEvent, AuditRole, PricingEventType
from db.models.position_feedback import (
    PositionComment,
)
from db.models.position_feedback import (
    PositionOverride as PositionOverrideRow,
)

from .deps import auth_guard, get_session, get_tenant_id
from .security import require_role

#: Max length of a position number (mirrors the position_overrides column).
_POSITION_NUMBER_MAX_LEN = 64

_CENT = Decimal("0.01")


# -- wire models ---------------------------------------------------------------


class OverrideRequest(BaseModel):
    """Body of POST .../override (the reviewer identity is the session user)."""

    unit_price: Decimal
    note: str | None = Field(None, max_length=2000)


class OverrideResponse(BaseModel):
    """Result of POST .../override (prices as strings, per the contract)."""

    ok: bool
    override_id: str
    applied: list[str]
    unit_price: str
    reviewed_by: str


class OverrideDeleteResponse(BaseModel):
    """Result of DELETE .../override."""

    ok: bool
    override_id: str


class CommentRequest(BaseModel):
    """Body of POST .../comments (the author is the session user)."""

    body: str = Field(..., min_length=1, max_length=2000)


class CommentResponse(BaseModel):
    """Result of POST .../comments."""

    ok: bool
    comment_id: str
    author: str
    created_at: str


class CommentOut(BaseModel):
    """One comment of the per-position thread."""

    id: str
    position_number: str
    body: str
    author: str
    created_at: str


class CommentsResponse(BaseModel):
    """Result of GET .../comments (oldest first)."""

    comments: list[CommentOut] = Field(default_factory=list)


# -- helpers -------------------------------------------------------------------


def _price_str(value: Decimal | None) -> str | None:
    """Decimal -> string (or null), trailing zeros trimmed ("80.0000" -> "80")."""
    if value is None:
        return None
    text = f"{value:f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def _ensure_org(session: Session, org_id: str) -> None:
    """Auto-create an ephemeral org row for a fresh tenant (FK target).

    Same pattern as routes_pricing._ensure_org: the default org_id from
    ``get_tenant_id`` may not exist yet, and the override rows carry the FK.
    """
    org_uuid = uuid.UUID(str(org_id))
    if session.get(Organization, org_uuid) is None:
        session.add(
            Organization(
                id=org_uuid,
                name="Ephemeral Org",
                slug=f"ephemeral-{org_uuid.hex[:12]}",
            )
        )
        session.flush()


def _append_positions_audit(
    session: Session,
    org_id: str,
    *,
    summary: str,
    event: AuditEvent,
) -> None:
    """Append one org-scoped audit row on the request transaction.

    Mirrors the session path of ``_append_pricing_audit`` in
    routes_pricing.py: the row joins the request's transaction and commits
    with it - no orphaned audit entry when the override write rolls back, no
    missing audit when it commits.
    """
    session.add(
        AuditLog(
            org_id=uuid.UUID(str(org_id)),
            task_id="pricing-engine",
            agent_id="certus-positions-api",
            model="certus-positions-api",
            role=AuditRole.HUMAN,
            event=event,
            summary=summary,
        )
    )
    session.flush()


def _record_override_event(
    session: Session,
    org_id: str,
    *,
    tender_uuid: uuid.UUID,
    position_number: str,
    position_text: str | None,
    price: Decimal,
    note: str | None,
    override: PositionOverrideRow,
) -> None:
    """D11 edit event for one manual position override (unpaired path).

    Mirrors the unpaired branch of ``_record_feedback_event`` in
    routes_pricing.py: a position override has no suggestion event to pair
    with, so the EDIT event is constructed directly, carrying the corrected
    price and a payload linking the override row - the calibration input D11
    feeds on. Rides the request session, so the event commits
    transactionally with the override row and the audit row.
    """
    session.add(
        PricingEvent(
            org_id=uuid.UUID(str(org_id)),
            event_type=PricingEventType.EDIT.value,
            position_text=position_text,
            gaeb_code=position_number,
            suggestion={"corrected_price": str(price)},
            payload={
                "override_id": str(override.id),
                "tender_id": str(tender_uuid),
                "position_number": position_number,
            },
            note=note,
        )
    )
    session.flush()


def _pipeline_guard(
    store: dict[str, tuple[Pipeline, str, Any]],
    tender_id: str,
    org_id: str,
) -> tuple[Pipeline, Any]:
    """Resolve the review-flow tender (== pipeline id) for the acting org.

    Cross-org reads are a hard 404 - never leak existence across orgs (same
    posture as ``_get_pipeline`` in main.py).
    """
    entry = store.get(tender_id)
    if entry is None:
        raise HTTPException(status_code=404, detail=f"unknown pipeline {tender_id!r}")
    pipeline, owner_org, run_row_id = entry
    if str(owner_org) != str(org_id):
        raise HTTPException(status_code=404, detail=f"unknown pipeline {tender_id!r}")
    return pipeline, run_row_id


def _tender_uuid(session: Session, run_row_id: Any) -> uuid.UUID:
    """The durable tender identity overrides key on.

    Overrides must survive re-reconciliation (a fresh pipeline run), so they
    key on the tender row the pipeline references (``pipelines.tender_id``),
    never the in-memory pipeline id. Read on the RLS-scoped request session.
    """
    row = session.get(PipelineRun, run_row_id)
    if row is None:
        raise HTTPException(status_code=404, detail=f"unknown pipeline run {str(run_row_id)!r}")
    return row.tender_id


def _active_overrides(
    session: Session, org_id: str, tender_uuid: uuid.UUID
) -> list[PositionOverride]:
    """The tender's active override rows as pipeline inputs (ordered)."""
    rows = session.scalars(
        select(PositionOverrideRow)
        .where(
            PositionOverrideRow.org_id == uuid.UUID(str(org_id)),
            PositionOverrideRow.tender_id == tender_uuid,
        )
        .order_by(PositionOverrideRow.position_number.asc())
    ).all()
    return [
        PositionOverride(
            position_number=row.position_number,
            unit_price=row.unit_price,
            reviewed_by=row.created_by,
            note=row.note,
            prior_unit_price=row.prior_unit_price,
            prior_origin=row.prior_origin,
            prior_reviewed_by=row.prior_reviewed_by,
            prior_note=row.prior_note,
        )
        for row in rows
    ]


def _priced_position_of(pipeline: Pipeline, position_number: str) -> Any | None:
    """The pipeline's CURRENT priced position, or None when unpriced.

    The captured pre-override state (price, origin, reviewed_by, notes) is
    what a later DELETE reverts to for positions with no Preisspiegel
    selection (vault fills, estimates).
    """
    if pipeline.priced_lv is None:
        return None
    return next(
        (p for p in pipeline.priced_lv.positions if p.position_number == position_number),
        None,
    )


def _revert_instruction(row: PositionOverrideRow) -> PositionOverride:
    """Transient pipeline input carrying the deleted override's prior baseline."""
    return PositionOverride(
        position_number=row.position_number,
        unit_price=row.unit_price,
        reviewed_by=row.created_by,
        note=row.note,
        prior_unit_price=row.prior_unit_price,
        prior_origin=row.prior_origin,
        prior_reviewed_by=row.prior_reviewed_by,
        prior_note=row.prior_note,
    )


def _require_position_number(position_number: str) -> None:
    if len(position_number) > _POSITION_NUMBER_MAX_LEN:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Positionsnummer darf höchstens {_POSITION_NUMBER_MAX_LEN} Zeichen lang sein."
            ),
        )


# -- router --------------------------------------------------------------------


def create_positions_router(
    *,
    store: dict[str, tuple[Pipeline, str, Any]],
    persist_run_update: Any,
) -> APIRouter:
    """Build the position review router (org-scoped per request)."""

    router = APIRouter(prefix="/api/v1", tags=["positions"])

    @router.post(
        "/tenders/{tender_id}/positions/{position_number}/override",
        response_model=OverrideResponse,
    )
    def set_override(
        tender_id: str,
        position_number: str,
        body: OverrideRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(require_role("reviewer")),
    ) -> OverrideResponse:
        """Upsert ONE active manual price override and apply it at once.

        REVIEWER+ only (phase B2 role matrix: operational price writes; the
        estimator role is a 403, anonymous callers a 401). The reviewer
        identity is the AUTHENTICATED user's email (H2 - never the body).
        Legal only in RECONCILED so the T07 compliance gate re-runs on the
        modified LV; the durable PricedLV snapshot is persisted immediately,
        and the D11 edit event + HUMAN_OVERRIDE audit row ride the same
        request transaction.
        """
        _require_position_number(position_number)
        pipeline, run_row_id = _pipeline_guard(store, tender_id, org_id)
        if pipeline.stage is not PipelineStage.RECONCILED:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Overrides sind nur im Stadium 'reconciled' möglich "
                    f"(aktuell: {pipeline.stage.value})."
                ),
            )
        if body.unit_price is None or body.unit_price <= 0:
            raise HTTPException(
                status_code=400,
                detail="Manueller Preis muss positiv sein.",
            )
        price = body.unit_price.quantize(_CENT, rounding=ROUND_HALF_UP)
        if price <= 0:
            raise HTTPException(
                status_code=400,
                detail="Manueller Preis muss positiv sein.",
            )
        assert pipeline.tender is not None, "invariant: ingest() ran before reconcile()"
        tender_position = pipeline.tender.by_number(position_number)
        if tender_position is None:
            raise HTTPException(
                status_code=404,
                detail=f"Unbekannte Position {position_number!r}.",
            )
        _ensure_org(session, org_id)
        tender_uuid = _tender_uuid(session, run_row_id)
        reviewer = getattr(user, "email", None) or "anonymous"
        org_uuid = uuid.UUID(str(org_id))
        row = session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == org_uuid,
                PositionOverrideRow.tender_id == tender_uuid,
                PositionOverrideRow.position_number == position_number,
            )
        ).first()
        # Freeze the pre-override priced state at INSERT time (never refreshed
        # on update: the stored baseline is the true pre-override price even
        # after re-POSTs with new prices).
        prior = _priced_position_of(pipeline, position_number)
        # Idempotency gate (mirrors confirm in routes_pricing.py), snapshotted
        # BEFORE the mutation: a byte-identical re-POST writes NO new D11
        # event and NO new audit row, so double-clicks cannot inflate the
        # calibration trail. The apply still runs: it refreshes the stored
        # PricedLV after out-of-band changes (e.g. a fresh reconciliation)
        # and is idempotent itself.
        unchanged = (
            row is not None
            and row.unit_price == price
            and (row.note or None) == (body.note or None)
            and row.created_by == reviewer
        )
        if row is None:
            row = PositionOverrideRow(
                org_id=org_uuid,
                tender_id=tender_uuid,
                position_number=position_number,
                unit_price=price,
                note=body.note,
                created_by=reviewer,
                prior_unit_price=(
                    prior.unit_price if prior is not None and prior.unit_price is not None else None
                ),
                prior_origin=prior.origin.value if prior is not None else None,
                prior_reviewed_by=prior.reviewed_by if prior is not None else None,
                prior_note=prior.notes if prior is not None else None,
            )
            session.add(row)
            try:
                with session.begin_nested():
                    session.flush()
            except IntegrityError:
                # Upsert race: a concurrent POST won the UNIQUE insert. The
                # savepoint absorbed the conflict (the outer transaction,
                # including the org row above, stays intact), so re-select
                # the winner and update it (same semantics as the serial
                # path; this POST is a real change for the loser).
                row = session.scalars(
                    select(PositionOverrideRow).where(
                        PositionOverrideRow.org_id == org_uuid,
                        PositionOverrideRow.tender_id == tender_uuid,
                        PositionOverrideRow.position_number == position_number,
                    )
                ).one()
                row.unit_price = price
                row.note = body.note
                row.created_by = reviewer
                session.flush()
                unchanged = False
        else:
            # Upsert: ONE active override per position - a re-POST updates the
            # single active row (latest editor owns it) instead of stacking.
            row.unit_price = price
            row.note = body.note
            row.created_by = reviewer
            session.flush()
        if not unchanged:
            _record_override_event(
                session,
                org_id,
                tender_uuid=tender_uuid,
                position_number=position_number,
                position_text=tender_position.kurztext,
                price=price,
                note=body.note,
                override=row,
            )
        applied: list[str] = []
        try:
            # Re-applies EVERY active override of the tender (not just this
            # one) so the stored PricedLV reflects the full override state;
            # idempotent, and positions whose override was deleted revert to
            # their quote-derived price here.
            applied = pipeline.apply_position_overrides(
                _active_overrides(session, org_id, tender_uuid)
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PipelineStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Persist FIRST (durable snapshot), then audit on the request
        # transaction - same discipline as the vault-fills endpoint. The
        # unchanged gate covers BOTH the D11 event above and this audit row:
        # a byte-identical re-POST is not a new decision.
        persist_run_update(run_row_id, org_id, pipeline)
        if not unchanged:
            _append_positions_audit(
                session,
                org_id,
                summary=(
                    f"{reviewer} overrode position {position_number} to price "
                    f"{_price_str(price)} on pipeline {pipeline.pipeline_id} "
                    f"(applied: {', '.join(applied) or '-'})"
                ),
                event=AuditEvent.HUMAN_OVERRIDE,
            )
        return OverrideResponse(
            ok=True,
            override_id=str(row.id),
            applied=applied,
            unit_price=_price_str(price) or "0",
            reviewed_by=reviewer,
        )

    @router.delete(
        "/tenders/{tender_id}/positions/{position_number}/override",
        response_model=OverrideDeleteResponse,
    )
    def delete_override(
        tender_id: str,
        position_number: str,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(require_role("reviewer")),
    ) -> OverrideDeleteResponse:
        """Remove the active manual override and revert the LV at once.

        Removing the row alone would strand the manual price on the stored
        PricedLV (export could ship it); so the delete mirrors set_override:
        the position reverts (quote-derived Preisspiegel selection first,
        else the override's frozen prior baseline for vault fills/estimates),
        the REMAINING overrides re-apply, and the durable snapshot persists
        in the same request. Audited as DECISION.
        """
        _require_position_number(position_number)
        pipeline, run_row_id = _pipeline_guard(store, tender_id, org_id)
        if pipeline.stage is not PipelineStage.RECONCILED:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Overrides sind nur im Stadium 'reconciled' möglich "
                    f"(aktuell: {pipeline.stage.value})."
                ),
            )
        _ensure_org(session, org_id)
        tender_uuid = _tender_uuid(session, run_row_id)
        row = session.scalars(
            select(PositionOverrideRow).where(
                PositionOverrideRow.org_id == uuid.UUID(str(org_id)),
                PositionOverrideRow.tender_id == tender_uuid,
                PositionOverrideRow.position_number == position_number,
            )
        ).first()
        if row is None:
            raise HTTPException(
                status_code=404,
                detail=f"Kein aktiver Override für Position {position_number!r}.",
            )
        override_id = str(row.id)
        revert = _revert_instruction(row)
        session.delete(row)
        session.flush()
        reverted: list[str] = []
        try:
            applied = pipeline.apply_position_overrides(
                _active_overrides(session, org_id, tender_uuid),
                reverts=[revert],
            )
            reverted = [n for n in applied if n == position_number]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except PipelineStateError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        # Persist FIRST (durable snapshot), then audit on the request
        # transaction - same discipline as set_override.
        persist_run_update(run_row_id, org_id, pipeline)
        _append_positions_audit(
            session,
            org_id,
            summary=(
                f"{getattr(user, 'email', None) or 'anonymous'} removed the manual "
                f"override for position {position_number} on tender {tender_id} "
                f"(override {override_id}, reverted: {(reverted and 'yes') or 'no'})"
            ),
            event=AuditEvent.DECISION,
        )
        return OverrideDeleteResponse(ok=True, override_id=override_id)

    @router.post(
        "/tenders/{tender_id}/positions/{position_number}/comments",
        response_model=CommentResponse,
    )
    def add_comment(
        tender_id: str,
        position_number: str,
        body: CommentRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        user: Any | None = Depends(require_role("reviewer")),
    ) -> CommentResponse:
        """Append one pilot comment to the per-position thread.

        The author is the AUTHENTICATED session user's email (H2 - the body
        carries no identity, so a client-supplied author is impossible).
        """
        _require_position_number(position_number)
        pipeline, run_row_id = _pipeline_guard(store, tender_id, org_id)
        assert pipeline.tender is not None, "invariant: ingest() ran before review"
        if pipeline.tender.by_number(position_number) is None:
            raise HTTPException(
                status_code=404,
                detail=f"Unbekannte Position {position_number!r}.",
            )
        _ensure_org(session, org_id)
        author = getattr(user, "email", None) or "anonymous"
        comment = PositionComment(
            org_id=uuid.UUID(str(org_id)),
            tender_id=_tender_uuid(session, run_row_id),
            position_number=position_number,
            body=body.body,
            author=author,
        )
        session.add(comment)
        session.flush()
        _append_positions_audit(
            session,
            org_id,
            summary=(
                f"{author} commented on position {position_number} of pipeline "
                f"{pipeline.pipeline_id}: {body.body[:120]!r}"
            ),
            event=AuditEvent.DECISION,
        )
        return CommentResponse(
            ok=True,
            comment_id=str(comment.id),
            author=author,
            created_at=comment.created_at.isoformat(),
        )

    @router.get(
        "/tenders/{tender_id}/positions/{position_number}/comments",
        response_model=CommentsResponse,
    )
    def list_comments(
        tender_id: str,
        position_number: str,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
        _user: Any | None = Depends(auth_guard),
    ) -> CommentsResponse:
        """List the per-position comment thread, oldest first (org-scoped)."""
        _require_position_number(position_number)
        _pipeline, run_row_id = _pipeline_guard(store, tender_id, org_id)
        rows = session.scalars(
            select(PositionComment)
            .where(
                PositionComment.org_id == uuid.UUID(str(org_id)),
                PositionComment.tender_id == _tender_uuid(session, run_row_id),
                PositionComment.position_number == position_number,
            )
            .order_by(PositionComment.created_at.asc())
        ).all()
        return CommentsResponse(
            comments=[
                CommentOut(
                    id=str(row.id),
                    position_number=row.position_number,
                    body=row.body,
                    author=row.author,
                    created_at=row.created_at.isoformat(),
                )
                for row in rows
            ]
        )

    return router
