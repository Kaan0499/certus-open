"""OSINT intelligence API - expose the OSINT layer to the product.

Read-only endpoints over the intelligence layer (entities, awards, contractor
profiles, market snapshots). Follows the persistence-router conventions:

- session cookie (``certus_session``) required -> 401 unauthenticated;
- ``session_factory`` required; when None the router is mounted but every
  route answers 503 (intelligence layer not configured);
- market data is global/public (same for every tenant); contractor-specific
  responses are not org-scoped in this pass (the schema carries an optional
  ``org_id`` for future claiming).

Endpoints:

    GET /api/v1/intelligence/contractors                 list profile summaries
    GET /api/v1/intelligence/contractors/{entity_id}     full profile + trends
    GET /api/v1/intelligence/competitors                 who competes for a tender
    GET /api/v1/intelligence/market/overview             Austrian headline stat
    GET /api/v1/intelligence/market/regional             9 Austrian states
    GET /api/v1/intelligence/market/trends               trending sectors + seasonality
    GET /api/v1/intelligence/awards                      searchable award records
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.auth_store import AuthStore
from core.osint.market_intel import (
    compute_austrian_overview,
    compute_regional_breakdown,
    detect_seasonality,
    trending_sectors,
)
from core.osint.queries import competitors_for_tender
from db.models import AwardRecord, ContractorProfile, Entity, MarketSnapshot

# --------------------------------------------------------------------------
# Wire schemas (typed JSON responses)
# --------------------------------------------------------------------------


class ContractorSummary(BaseModel):
    entity_id: str
    name: str | None = None
    total_awards: int
    total_award_value: float | None = None
    avg_contract_value: float | None = None
    active_regions: list[str] = Field(default_factory=list)
    active_cpv_codes: list[str] = Field(default_factory=list)
    is_active: bool
    last_award_date: str | None = None


class ContractorDetail(ContractorSummary):
    median_contract_value: float | None = None
    win_rate_estimate: float | None = None
    first_award_date: str | None = None
    awards_last_12m: int
    value_last_12m: float | None = None
    profile_data: dict | None = None
    computed_at: str


class Competitor(BaseModel):
    entity_id: str
    name: str
    relevance_score: int
    total_awards: int
    total_award_value: float | None = None
    avg_contract_value: float | None = None
    active_regions: list[str] = Field(default_factory=list)
    active_cpv_codes: list[str] = Field(default_factory=list)
    is_active: bool
    last_award_date: str | None = None
    # Bidding-strength signals behind the relevance score (see
    # core/osint/queries.competitors_for_tender): wins in the last 12 months
    # and share of the segment's award volume over the last 24.
    awards_last_12m: int = 0
    segment_share: float | None = None


class MarketOverview(BaseModel):
    period_start: str
    period_end: str
    region: str | None = None
    total_notices: int
    total_awards: int
    total_award_value: float | None = None
    avg_award_value: float | None = None
    unique_contractors: int
    unique_authorities: int
    top_contractors: list[dict] = Field(default_factory=list)
    top_authorities: list[dict] = Field(default_factory=list)


class AwardOut(BaseModel):
    notice_id: str | None = None
    tender_title: str
    winner_entity_id: str | None = None
    winner_name: str | None = None
    authority_name: str | None = None
    award_value: float | None = None
    currency: str
    award_date: str
    region: str | None = None
    procedure_type: str | None = None
    source: str
    source_url: str


# --------------------------------------------------------------------------
# Router factory
# --------------------------------------------------------------------------


def _snapshot_out(snapshot: MarketSnapshot) -> dict:
    return {
        "period_start": snapshot.period_start.isoformat(),
        "period_end": snapshot.period_end.isoformat(),
        "region": snapshot.region,
        "total_notices": snapshot.total_notices,
        "total_awards": snapshot.total_awards,
        "total_award_value": (
            float(snapshot.total_award_value) if snapshot.total_award_value is not None else None
        ),
        "avg_award_value": (
            float(snapshot.avg_award_value) if snapshot.avg_award_value is not None else None
        ),
        "unique_contractors": snapshot.unique_contractors,
        "unique_authorities": snapshot.unique_authorities,
        "top_contractors": snapshot.top_contractors or [],
        "top_authorities": snapshot.top_authorities or [],
    }


async def _resolve_top_names(
    session: AsyncSession,
    entries: list[dict],
) -> list[dict]:
    """Fill ``name`` into id-only top-contractor / top-authority entries.

    The stored snapshots keep entity ids only; the API resolves canonical
    names so the UI can render a ranked list instead of raw UUIDs. Malformed
    ids are skipped (never 500 the market endpoint).
    """
    ids: list[uuid.UUID] = []
    for e in entries:
        raw = e.get("entity_id")
        if not raw:
            continue
        try:
            ids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if not ids:
        return entries
    entities = (await session.execute(select(Entity).where(Entity.id.in_(ids)))).scalars().all()
    by_id = {str(e.id): e.canonical_name for e in entities}
    return [{**e, "name": by_id.get(e["entity_id"])} for e in entries]


async def _latest_overview(
    session: AsyncSession,
    *,
    factory: async_sessionmaker[AsyncSession],
) -> MarketSnapshot:
    """Newest stored Austrian overview, or compute one on demand (fresh DB)."""
    row = await session.scalar(
        select(MarketSnapshot)
        .where(MarketSnapshot.region.is_(None))
        .order_by(MarketSnapshot.period_start.desc())
        .limit(1)
    )
    if row is not None:
        return row
    return await compute_austrian_overview(factory)


async def _latest_regional(
    session: AsyncSession,
    *,
    factory: async_sessionmaker[AsyncSession],
) -> list[MarketSnapshot]:
    """Newest snapshot per stored region, or compute all 9 on demand."""
    rows = (
        (
            await session.execute(
                select(MarketSnapshot)
                .where(MarketSnapshot.region.is_not(None))
                .order_by(MarketSnapshot.period_start.desc())
            )
        )
        .scalars()
        .all()
    )
    if rows:
        by_region: dict[str, MarketSnapshot] = {}
        for row in rows:
            by_region.setdefault(row.region, row)
        return [snap for _, snap in sorted(by_region.items())]
    return await compute_regional_breakdown(factory)


def create_intelligence_router(
    store: AuthStore,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> APIRouter:
    router = APIRouter()

    def _db() -> AsyncSession:
        if session_factory is None:
            raise HTTPException(
                status_code=503,
                detail="intelligence layer is not configured (session_factory)",
            )
        return session_factory()

    def _require_auth(request: Request) -> None:
        token = request.cookies.get("certus_session")
        if not token or store.user_for_token(token) is None:
            raise HTTPException(status_code=401, detail="Nicht angemeldet.")

    async def _profile_summary(profile: ContractorProfile, session: AsyncSession) -> dict:
        entity = await session.get(Entity, profile.entity_id)
        return {
            "entity_id": str(profile.entity_id),
            "name": entity.canonical_name if entity else None,
            "total_awards": profile.total_awards,
            "total_award_value": (
                float(profile.total_award_value) if profile.total_award_value is not None else None
            ),
            "avg_contract_value": (
                float(profile.avg_contract_value)
                if profile.avg_contract_value is not None
                else None
            ),
            "active_regions": profile.active_regions or [],
            "active_cpv_codes": profile.active_cpv_codes or [],
            "is_active": profile.is_active,
            "last_award_date": (
                profile.last_award_date.isoformat() if profile.last_award_date else None
            ),
        }

    async def _award_out(award: AwardRecord, session: AsyncSession) -> dict:
        winner = None
        authority = None
        if award.winner_entity_id:
            winner = await session.get(Entity, award.winner_entity_id)
        if award.contracting_authority_entity_id:
            authority = await session.get(Entity, award.contracting_authority_entity_id)
        return {
            "notice_id": award.notice_id,
            "tender_title": award.tender_title,
            "winner_entity_id": (str(award.winner_entity_id) if award.winner_entity_id else None),
            "winner_name": winner.canonical_name if winner else None,
            "authority_name": authority.canonical_name if authority else None,
            "award_value": (float(award.award_value) if award.award_value is not None else None),
            "currency": award.currency,
            "award_date": award.award_date.isoformat(),
            "region": award.region,
            "procedure_type": award.procedure_type,
            "source": award.source.value,
            "source_url": award.source_url,
        }

    @router.get(
        "/api/v1/intelligence/contractors",
        response_model=list[ContractorSummary],
    )
    async def list_contractors(
        request: Request,
        region: str | None = Query(default=None),
        cpv_code: str | None = Query(default=None),
        active_only: bool = Query(default=False),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict]:
        """List ContractorProfile summaries, filterable by region/cpv/activity."""
        _require_auth(request)
        async with _db() as session:
            result = await session.execute(select(ContractorProfile))
            profiles = list(result.scalars().all())
            if region:
                profiles = [p for p in profiles if region in (p.active_regions or [])]
            if cpv_code:
                prefix = cpv_code[:4]
                profiles = [
                    p
                    for p in profiles
                    if any(str(c).startswith(prefix) for c in (p.active_cpv_codes or []))
                ]
            if active_only:
                profiles = [p for p in profiles if p.is_active]
            profiles.sort(key=lambda p: p.total_award_value or 0, reverse=True)
            page = profiles[offset : offset + limit]
            return [await _profile_summary(p, session) for p in page]

    @router.get(
        "/api/v1/intelligence/contractors/{entity_id}",
        response_model=ContractorDetail,
    )
    async def get_contractor(request: Request, entity_id: str) -> dict:
        """Full contractor profile with quarterly trends."""
        _require_auth(request)
        try:
            uid = uuid.UUID(entity_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="ungültige entity_id") from exc
        async with _db() as session:
            profile = await session.scalar(
                select(ContractorProfile).where(ContractorProfile.entity_id == uid)
            )
            if profile is None:
                raise HTTPException(status_code=404, detail="unbekannter Auftragnehmer")
            summary = await _profile_summary(profile, session)
            summary.update(
                {
                    "median_contract_value": (
                        float(profile.median_contract_value)
                        if profile.median_contract_value is not None
                        else None
                    ),
                    "win_rate_estimate": profile.win_rate_estimate,
                    "first_award_date": (
                        profile.first_award_date.isoformat() if profile.first_award_date else None
                    ),
                    "awards_last_12m": profile.awards_last_12m,
                    "value_last_12m": (
                        float(profile.value_last_12m)
                        if profile.value_last_12m is not None
                        else None
                    ),
                    "profile_data": profile.profile_data,
                    "computed_at": (profile.computed_at.isoformat() if profile.computed_at else ""),
                }
            )
            return summary

    @router.get(
        "/api/v1/intelligence/competitors",
        response_model=list[Competitor],
    )
    async def get_competitors(
        request: Request,
        cpv_codes: str = Query(...),
        region: str | None = Query(default=None),
        value_min: float | None = Query(default=None),
        value_max: float | None = Query(default=None),
        limit: int = Query(default=10, ge=1, le=50),
    ) -> list[dict]:
        """Who competes for THIS tender (the key product feature)."""
        _require_auth(request)
        if session_factory is None:
            raise HTTPException(status_code=503, detail="intelligence not configured")
        codes = [c.strip() for c in cpv_codes.split(",") if c.strip()]
        if not codes:
            raise HTTPException(status_code=400, detail="cpv_codes ist erforderlich")
        return await competitors_for_tender(
            session_factory,
            cpv_codes=codes,
            region=region,
            value_min=value_min,
            value_max=value_max,
            limit=limit,
        )

    @router.get(
        "/api/v1/intelligence/market/overview",
        response_model=MarketOverview,
    )
    async def market_overview(request: Request) -> dict:
        """Latest Austrian construction MarketSnapshot."""
        _require_auth(request)
        if session_factory is None:
            raise HTTPException(status_code=503, detail="intelligence not configured")
        async with session_factory() as session:
            snapshot = await _latest_overview(session, factory=session_factory)
            out = _snapshot_out(snapshot)
            out["top_contractors"] = await _resolve_top_names(session, out["top_contractors"])
            out["top_authorities"] = await _resolve_top_names(session, out["top_authorities"])
            return out

    @router.get(
        "/api/v1/intelligence/market/regional",
        response_model=list[MarketOverview],
    )
    async def market_regional(request: Request) -> list[dict]:
        """Regional snapshots (9 Austrian states)."""
        _require_auth(request)
        if session_factory is None:
            raise HTTPException(status_code=503, detail="intelligence not configured")
        async with session_factory() as session:
            snapshots = await _latest_regional(session, factory=session_factory)
            out = [_snapshot_out(s) for s in snapshots]
            for snap in out:
                snap["top_contractors"] = await _resolve_top_names(session, snap["top_contractors"])
                snap["top_authorities"] = await _resolve_top_names(session, snap["top_authorities"])
            return out

    @router.get("/api/v1/intelligence/market/trends")
    async def market_trends(
        request: Request,
        months: int = Query(default=6, ge=1, le=24),
    ) -> dict:
        """Trending sectors + seasonality for the dashboard."""
        _require_auth(request)
        if session_factory is None:
            raise HTTPException(status_code=503, detail="intelligence not configured")
        trends = await trending_sectors(session_factory, months=months)
        seasonality = await detect_seasonality(session_factory, cpv_prefix="45", years=2)
        return {
            "trending_sectors": trends,
            "seasonality": seasonality,
            "as_of": date.today().isoformat(),
        }

    @router.get(
        "/api/v1/intelligence/awards",
        response_model=list[AwardOut],
    )
    async def list_awards(
        request: Request,
        winner_name: str | None = Query(default=None),
        cpv_code: str | None = Query(default=None),
        region: str | None = Query(default=None),
        date_from: date | None = Query(default=None),
        date_to: date | None = Query(default=None),
        limit: int = Query(default=50, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
    ) -> list[dict]:
        """Award records, filterable by winner name / cpv / region / date."""
        _require_auth(request)
        async with _db() as session:
            stmt = select(AwardRecord)
            if date_from:
                stmt = stmt.where(AwardRecord.award_date >= date_from)
            if date_to:
                stmt = stmt.where(AwardRecord.award_date <= date_to)
            if region:
                stmt = stmt.where(AwardRecord.region == region)
            rows = (await session.execute(stmt)).scalars().all()

            # Winner-name + CPV filters need entity/cpv inspection -> Python.
            prefix = cpv_code[:4] if cpv_code else None
            name_filter = winner_name.lower() if winner_name else None
            winner_ids: set = set()
            if name_filter:
                entities = (await session.execute(select(Entity))).scalars().all()
                winner_ids = {
                    e.id
                    for e in entities
                    if name_filter in e.canonical_name.lower()
                    or any(name_filter in v.lower() for v in (e.name_variants or []))
                }
                if not winner_ids:
                    # No entity matches the name: an empty set must mean
                    # "no results", NOT "no filter".
                    return []

            out: list[dict] = []
            for award in rows:
                if prefix is not None and not any(
                    str(c).startswith(prefix) for c in (award.cpv_codes or [])
                ):
                    continue
                if name_filter is not None and award.winner_entity_id not in winner_ids:
                    continue
                out.append(await _award_out(award, session))
            out.sort(key=lambda a: a["award_date"], reverse=True)
            return out[offset : offset + limit]

    return router


__all__ = ["create_intelligence_router"]
