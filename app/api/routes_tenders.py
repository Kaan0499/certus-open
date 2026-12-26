"""Tender discovery API - browse public tenders, save searches, get alerts.

Endpoints:
    GET  /api/v1/tenders               paginated list with filters
    GET  /api/v1/tenders/{id}          detail
    POST /api/v1/tenders/searches      create saved search
    GET  /api/v1/tenders/searches      list saved searches
    DELETE /api/v1/tenders/searches/{id}  delete own saved search
    GET  /api/v1/tenders/alerts        matching saved-search alerts
"""

from __future__ import annotations

import contextlib
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth_store import AuthStore
from app.api.deps import get_tenant_id
from db.models import SavedSearch, TenderNotice
from db.models.enums import NoticeSource

# --------------------------------------------------------------------------
# Wire schemas
# --------------------------------------------------------------------------


class TenderListItem(BaseModel):
    id: str
    title: str
    authority: str | None = None
    deadline: str | None = None
    publication_date: str | None = None
    estimated_value: float | None = None
    currency: str | None = None
    cpv_codes: list[str] = Field(default_factory=list)
    procedure_type: str | None = None
    source: str
    source_url: str


class TenderDetail(TenderListItem):
    description: str | None = None
    cpv_codes_full: list[str] = Field(default_factory=list)
    country: str = "AT"
    threshold_type: str | None = None
    award_result: dict | None = None
    raw_xml: dict | None = None
    ingested_at: str


class SavedSearchCreate(BaseModel):
    name: str
    filters: dict = Field(default_factory=dict)


class SavedSearchOut(BaseModel):
    id: str
    name: str
    filters: dict
    created_at: str


class AlertItem(BaseModel):
    search_id: str
    search_name: str
    matched_count: int
    notices: list[TenderListItem]


class TenderListResponse(BaseModel):
    items: list[TenderListItem]
    total: int
    page: int
    page_size: int


class TenderAlertsResponse(BaseModel):
    alerts: list[AlertItem]


# --------------------------------------------------------------------------
# Router factory
# --------------------------------------------------------------------------


def create_tenders_router(
    store: AuthStore,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> APIRouter:
    router = APIRouter()

    def _db() -> AsyncSession:
        if session_factory is None:
            raise HTTPException(status_code=503, detail="tender discovery not configured")
        return session_factory()

    def _require_auth(request: Request) -> None:
        token = request.cookies.get("certus_session")
        if not token or store.user_for_token(token) is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")

    def _cpv_cond(session: AsyncSession, code: str):
        """Portable containment for StringArrayType (ARRAY(Text) on PG, JSON elsewhere).

        `.has()` is JSONB-only and raises AttributeError on both variants, so branch
        on the dialect: PG gets `code = ANY(cpv_codes)`, JSON engines get a
        quoted-token text match over the serialized array.
        """
        if session.get_bind().dialect.name == "postgresql":
            return TenderNotice.cpv_codes.any(code)
        return cast(TenderNotice.cpv_codes, String).ilike(f'%"{code}"%')

    def _notice_out(n: TenderNotice) -> dict:
        cpv = n.cpv_codes or []
        ca = n.contracting_authority or {}
        return TenderListItem(
            id=str(n.id),
            title=n.title,
            authority=ca.get("name") if ca else None,
            deadline=n.deadline.isoformat() if n.deadline else None,
            publication_date=n.publication_date.isoformat() if n.publication_date else None,
            estimated_value=float(n.estimated_value) if n.estimated_value is not None else None,
            currency=n.currency,
            cpv_codes=cpv[:3],
            procedure_type=n.procedure_type.value if n.procedure_type else None,
            source=n.source.value if n.source else None,
            source_url=n.source_url,
        ).model_dump()

    def _notice_detail_out(n: TenderNotice) -> dict:
        base = _notice_out(n)
        base.update(
            {
                "description": n.description,
                "cpv_codes_full": n.cpv_codes or [],
                "country": n.country,
                "threshold_type": n.threshold_type.value if n.threshold_type else None,
                "award_result": n.award_result,
                "raw_xml": n.raw_xml,
                "ingested_at": n.ingested_at.isoformat() if n.ingested_at else "",
            }
        )
        return base

    @router.get("/api/v1/tenders", response_model=TenderListResponse)
    async def list_tenders(
        request: Request,
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=25, ge=1, le=100),
        q: str | None = Query(default=None),
        cpv: str | None = Query(default=None),
        deadline_after: str | None = Query(default=None),
        deadline_before: str | None = Query(default=None),
        authority: str | None = Query(default=None),
        source: str | None = Query(default=None),
        has_deadline: bool | None = Query(default=None),
        sort: str = Query(default="-publication_date"),
        org_id: str = Depends(get_tenant_id),
    ) -> dict:
        _require_auth(request)
        async with _db() as session:
            org_uuid = uuid.UUID(org_id)

            conds: list = [
                or_(
                    TenderNotice.org_id == org_uuid,
                    TenderNotice.org_id.is_(None),
                )
            ]

            if q:
                conds.append(
                    or_(
                        TenderNotice.title.ilike(f"%{q}%"),
                        TenderNotice.description.ilike(f"%{q}%"),
                    )
                )

            if cpv:
                for c in [c.strip() for c in cpv.split(",") if c.strip()]:
                    conds.append(_cpv_cond(session, c))

            if deadline_after:
                with contextlib.suppress(ValueError):
                    conds.append(TenderNotice.deadline >= datetime.fromisoformat(deadline_after))

            if deadline_before:
                with contextlib.suppress(ValueError):
                    conds.append(TenderNotice.deadline <= datetime.fromisoformat(deadline_before))

            if has_deadline is True:
                conds.append(TenderNotice.deadline.is_not(None))
            elif has_deadline is False:
                conds.append(TenderNotice.deadline.is_(None))

            if authority:
                conds.append(TenderNotice.contracting_authority.is_not(None))
                conds.append(TenderNotice.contracting_authority["name"].ilike(f"%{authority}%"))

            if source == "ted":
                conds.append(TenderNotice.source == NoticeSource.TED)
            elif source == "usp":
                conds.append(TenderNotice.source == NoticeSource.USP)

            if sort == "-estimated_value":
                order_by = TenderNotice.estimated_value.desc()
            elif sort == "deadline":
                order_by = TenderNotice.deadline.asc()
            else:
                order_by = TenderNotice.publication_date.desc()

            stmt = select(TenderNotice).where(*conds).order_by(order_by)
            count_stmt = select(func.count()).select_from(TenderNotice).where(*conds)

            total_result = await session.execute(count_stmt)
            total = total_result.scalar_one()

            offset = (page - 1) * page_size
            result = await session.execute(stmt.offset(offset).limit(page_size))
            notices = result.scalars().all()
            items = [_notice_out(n) for n in notices]

            return TenderListResponse(
                items=items, total=total, page=page, page_size=page_size
            ).model_dump()

    @router.post("/api/v1/tenders/searches", response_model=SavedSearchOut, status_code=201)
    async def create_search(
        request: Request,
        body: SavedSearchCreate,
        org_id: str = Depends(get_tenant_id),
    ) -> dict:
        _require_auth(request)
        async with _db() as session:
            org_uuid = uuid.UUID(org_id)
            search = SavedSearch(
                id=uuid.uuid4(),
                org_id=org_uuid,
                name=body.name,
                filters=body.filters,
            )
            session.add(search)
            await session.flush()
            await session.commit()
            await session.refresh(search)
            return SavedSearchOut(
                id=str(search.id),
                name=search.name,
                filters=search.filters,
                created_at=search.created_at.isoformat() if search.created_at else "",
            ).model_dump()

    @router.get("/api/v1/tenders/searches", response_model=list[SavedSearchOut])
    async def list_searches(request: Request, org_id: str = Depends(get_tenant_id)) -> list[dict]:
        _require_auth(request)
        async with _db() as session:
            result = await session.execute(
                select(SavedSearch).where(SavedSearch.org_id == uuid.UUID(org_id))
            )
            searches = result.scalars().all()
            return [
                SavedSearchOut(
                    id=str(s.id),
                    name=s.name,
                    filters=s.filters,
                    created_at=s.created_at.isoformat() if s.created_at else "",
                ).model_dump()
                for s in searches
            ]

    @router.delete("/api/v1/tenders/searches/{search_id}", status_code=204)
    async def delete_search(
        request: Request,
        search_id: str,
        org_id: str = Depends(get_tenant_id),
    ) -> None:
        _require_auth(request)
        async with _db() as session:
            result = await session.execute(
                select(SavedSearch).where(SavedSearch.id == uuid.UUID(search_id))
            )
            search = result.scalar_one_or_none()
            if search is None:
                raise HTTPException(status_code=404, detail="Gespeicherte Suche nicht gefunden")
            if str(search.org_id) != org_id:
                raise HTTPException(status_code=404, detail="Gespeicherte Suche nicht gefunden")
            await session.delete(search)
            await session.commit()

    @router.get("/api/v1/tenders/alerts", response_model=TenderAlertsResponse)
    async def list_alerts(
        request: Request,
        days: int = Query(default=14, ge=1, le=90),
        org_id: str = Depends(get_tenant_id),
    ) -> dict:
        _require_auth(request)
        async with _db() as session:
            result = await session.execute(
                select(SavedSearch).where(SavedSearch.org_id == uuid.UUID(org_id))
            )
            searches = result.scalars().all()

            now = datetime.now(UTC)
            cutoff = now + timedelta(days=days)

            alerts = []
            for search in searches:
                filters = search.filters or {}
                stmt = select(TenderNotice).where(
                    and_(
                        or_(
                            TenderNotice.org_id == uuid.UUID(org_id),
                            TenderNotice.org_id.is_(None),
                        ),
                        TenderNotice.deadline.is_not(None),
                        TenderNotice.deadline >= now,
                        TenderNotice.deadline <= cutoff,
                        TenderNotice.ingested_at >= search.created_at,
                    )
                )

                if filters.get("source"):
                    src = filters["source"]
                    if src == "ted":
                        stmt = stmt.where(TenderNotice.source == NoticeSource.TED)
                    elif src == "usp":
                        stmt = stmt.where(TenderNotice.source == NoticeSource.USP)

                if filters.get("cpv"):
                    for c in [c.strip() for c in str(filters["cpv"]).split(",") if c.strip()]:
                        stmt = stmt.where(_cpv_cond(session, c))

                if filters.get("q"):
                    q_val = filters["q"]
                    stmt = stmt.where(
                        or_(
                            TenderNotice.title.ilike(f"%{q_val}%"),
                            TenderNotice.description.ilike(f"%{q_val}%"),
                        )
                    )

                count_result = await session.execute(stmt)
                matched = count_result.scalars().all()

                if matched:
                    items = [_notice_out(n) for n in matched[:10]]
                    alerts.append(
                        AlertItem(
                            search_id=str(search.id),
                            search_name=search.name,
                            matched_count=len(matched),
                            notices=items,
                        ).model_dump()
                    )

            return TenderAlertsResponse(alerts=alerts).model_dump()

    # NOTE: declared AFTER the static /searches and /alerts routes so the
    # parameterized /{tender_id} route cannot shadow them.
    @router.get("/api/v1/tenders/{tender_id}", response_model=TenderDetail)
    async def get_tender(
        request: Request, tender_id: str, org_id: str = Depends(get_tenant_id)
    ) -> dict:
        _require_auth(request)
        async with _db() as session:
            try:
                uid = uuid.UUID(tender_id)
            except ValueError:
                raise HTTPException(status_code=400, detail="ungültige id") from None
            result = await session.execute(select(TenderNotice).where(TenderNotice.id == uid))
            notice = result.scalar_one_or_none()
            if notice is None:
                raise HTTPException(status_code=404, detail="Ausschreibung nicht gefunden")
            if notice.org_id is not None and str(notice.org_id) != org_id:
                raise HTTPException(status_code=404, detail="Ausschreibung nicht gefunden")
            return _notice_detail_out(notice).model_dump()

    return router


__all__ = ["create_tenders_router"]
