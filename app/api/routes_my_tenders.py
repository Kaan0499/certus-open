"""\"Meine Angebote\" list API - THIS org's own uploaded tenders.

    GET /api/v1/tenders/mine   paginated list of the caller's uploaded
                               .ONLV tenders with stage, position count and
                               last activity (newest upload first)

Distinct from the tender discovery surface (routes_tenders.py, GET
/api/v1/tenders over public TenderNotice records): this endpoint reads the
org's own ``tenders`` rows joined with their ``pipelines`` state so one list
row carries everything the overview table renders - and enough of the upload
contract (TenderUploadResult fields) to hydrate the UI pipeline context when
the user opens a tender.

Ordering note: registered in ``main.py`` BEFORE the discovery router so the
static ``/tenders/mine`` wins over the discovery router's parameterized
``/tenders/{tender_id}``.
"""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from db.models import PipelineRun, Tender

from .deps import auth_guard, get_session, get_tenant_id

__all__ = ["MyTenderItem", "MyTenderListResponse", "create_my_tenders_router"]


# --------------------------------------------------------------------------
# Wire shapes (mirrored in app/web/src/api/types.ts)
# --------------------------------------------------------------------------


class MyTenderItem(BaseModel):
    """One row of the \"Meine Angebote\" table.

    ``tender_id`` is the durable tenders-row id; ``pipeline_id`` is the
    orchestrator pipeline id (``pipe_...``) - the id every pipeline endpoint
    and the UI contract use as the tender handle.
    """

    tender_id: str
    pipeline_id: str
    title: str
    auftraggeber: str | None = None
    stage: str
    position_count: int
    trade_package_count: int | None = None
    price_status: str
    onlv_version: str | None = None
    source_document_id: str | None = None
    created_at: str
    last_activity_at: str


class MyTenderListResponse(BaseModel):
    items: list[MyTenderItem]
    total: int
    limit: int
    offset: int


def _item_of(tender: Tender, run: PipelineRun | None) -> MyTenderItem:
    """Build one list row from the tender row + its pipeline snapshot.

    The pipeline ``state_data`` JSON holds the full orchestrator snapshot
    (pipeline_id, stage, tender dump with positions/auftraggeber/...). A
    tender whose pipeline row is missing (legacy/broken upload) degrades to
    stage "created" with counts from the parsed tender copy - the row is
    listed either way, never hidden.
    """
    state: dict[str, Any] = (run.state_data if run is not None else None) or {}
    tender_state: dict[str, Any] = (
        state.get("tender")
        or (tender.parsed_data if isinstance(tender.parsed_data, dict) else {})
        or {}
    )
    package_state: dict[str, Any] = state.get("package_set") or {}

    positions = tender_state.get("positions")
    position_count = len(positions) if isinstance(positions, list) else 0

    created_at = tender.created_at.isoformat() if tender.created_at else ""
    last_updated = (run.updated_at or run.created_at) if run is not None else None
    last_activity_at = (
        (last_updated or tender.created_at).isoformat()
        if (last_updated or tender.created_at)
        else ""
    )

    return MyTenderItem(
        tender_id=str(tender.id),
        pipeline_id=str(state.get("pipeline_id") or (run.id if run is not None else tender.id)),
        title=tender.title,
        auftraggeber=tender_state.get("auftraggeber"),
        stage=run.stage.value if run is not None else "created",
        position_count=position_count,
        trade_package_count=len(package_state["packages"])
        if isinstance(package_state.get("packages"), list)
        else None,
        price_status=str(tender_state.get("price_status") or "unpriced"),
        onlv_version=tender_state.get("onlv_version"),
        source_document_id=tender_state.get("source_document_id"),
        created_at=created_at,
        last_activity_at=last_activity_at,
    )


def create_my_tenders_router() -> APIRouter:
    """Build the \"Meine Angebote\" router (tenant-scoped, sync store)."""
    router = APIRouter(tags=["tenders"])

    @router.get("/api/v1/tenders/mine", response_model=MyTenderListResponse)
    def list_my_tenders(
        limit: int = Query(default=20, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
        session: Session = Depends(get_session),
    ) -> MyTenderListResponse:
        """GET /api/v1/tenders/mine - the caller's uploaded tenders, newest first.

        Tenant-scoped twice over: the request session carries the
        ``app.tenant_id`` GUC (Postgres RLS, deps.get_tenant_id) AND the query
        filters ``org_id`` explicitly (portable across engines, defense in
        depth). Pagination is limit/offset like the sibling list endpoints.
        """
        try:
            org_uuid = uuid.UUID(str(org_id))
        except ValueError:
            return MyTenderListResponse(items=[], total=0, limit=limit, offset=offset)

        total = (
            session.scalar(
                select(func.count()).select_from(Tender).where(Tender.org_id == org_uuid)
            )
            or 0
        )
        rows = session.execute(
            select(Tender, PipelineRun)
            .outerjoin(PipelineRun, PipelineRun.tender_id == Tender.id)
            .where(Tender.org_id == org_uuid)
            .order_by(Tender.created_at.desc(), Tender.id.desc())
            .offset(offset)
            .limit(limit)
        ).all()
        return MyTenderListResponse(
            items=[_item_of(tender, run) for tender, run in rows],
            total=total,
            limit=limit,
            offset=offset,
        )

    return router
