"""Org settings router (P1d + plan §3.2): read/update org-level settings.

    from app.api.routes_org import create_org_market_router
    app.include_router(create_org_market_router(session_factory=sync_sf))

Endpoints (auth-protected; the acting org is the session's own tenant):

    GET   /api/v1/org/market                   -> {"market": "at"|"de"}
    PATCH /api/v1/org/market                   body {"market": "at"|"de"} -> updated
    GET   /api/v1/org/pricing-preferences      -> {default_pricing_region, default_atlas_source}
    PATCH /api/v1/org/pricing-preferences      body {default_pricing_region?, default_atlas_source?}

RLS note (mirrors main.py::_get_org_market): ``organizations`` is the tenant
ROOT table, not tenant data the ``app.tenant_id`` GUC meaningfully gates -
org settings are read/written through the PRIVILEGED session factory, exactly
like the market resolution the pipeline gates already use. No new tables.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select

from core.organizations import get_org_market
from db.models import CONSENT_KIND_SKILLS_CARDS, Organization, OrgConsent
from db.models.enums import ConsentStatus
from spec.contracts.base import utc_now
from spec.contracts.packaging import Trade

from .deps import auth_guard, get_tenant_id
from .schemas_org import (
    OrgMarketResponse,
    OrgMarketUpdateRequest,
    OrgPricingPreferencesResponse,
    OrgPricingPreferencesUpdateRequest,
    SkillsConsentGrantRequest,
    SkillsConsentResponse,
    SkillsConsentRevokeRequest,
)
from .security import require_role


def create_org_market_router(
    session_factory: Callable[[], Any] | None = None,
) -> APIRouter:
    """Build the org-settings router on a PRIVILEGED session factory.

    Args:
        session_factory: privileged (non-RLS) sync session factory for the
            org-row read/write. Defaults to a sessionmaker on
            CERTUS_DATABASE_URL; ``create_app`` passes its shared auth
            factory so the endpoint behaves exactly like ``_get_org_market``.
    """
    if session_factory is None:
        from core.persistence.config import session_factory as _sf

        session_factory = _sf()
    router = APIRouter(prefix="/api/v1/org", tags=["org"])

    @router.get("/market", response_model=OrgMarketResponse)
    def read_market(
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> OrgMarketResponse:
        """GET /api/v1/org/market - this org's market ("at" default)."""
        with session_factory() as session:
            return OrgMarketResponse(market=get_org_market(org_id, session))

    @router.patch("/market", response_model=OrgMarketResponse)
    def update_market(
        body: OrgMarketUpdateRequest,
        user: Any | None = Depends(require_role("admin")),
        org_id: str = Depends(get_tenant_id),
    ) -> OrgMarketResponse:
        """PATCH /api/v1/org/market - switch this org's market (422 invalid).

        ADMIN ONLY (role gate added with the market-switch UI, W4-F): the
        market changes the R15-R18 compliance rule set for every future
        pipeline run of the WHOLE org - an estimator-tier member must never
        be able to flip it from the TopBar. Reading stays open to any
        authenticated member (the chip is ambient metadata).
        """
        with session_factory() as session:
            org = session.scalar(
                select(Organization).where(Organization.id == uuid.UUID(str(org_id)))
            )
            if org is None:
                raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
            org.market = body.market
            session.commit()
            return OrgMarketResponse(market=org.market)

    return router


def create_org_pricing_preferences_router(
    session_factory: Callable[[], Any] | None = None,
) -> APIRouter:
    """Build the org pricing-preferences router on a PRIVILEGED session factory.

    Same posture as :func:`create_org_market_router`: the privileged
    (non-RLS) session factory owns the ``organizations`` row read/write; the
    acting org is the session's own tenant.

    PATCH semantics (JSON-merge style): a field NOT present in the body keeps
    its stored value, an explicit ``null`` clears it.
    """
    if session_factory is None:
        from core.persistence.config import session_factory as _sf

        session_factory = _sf()
    router = APIRouter(prefix="/api/v1/org", tags=["org"])

    @router.get("/pricing-preferences", response_model=OrgPricingPreferencesResponse)
    def read_pricing_preferences(
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> OrgPricingPreferencesResponse:
        """GET /api/v1/org/pricing-preferences - the stored settings (nulls = unset)."""
        with session_factory() as session:
            org = session.scalar(
                select(Organization).where(Organization.id == uuid.UUID(str(org_id)))
            )
            if org is None:
                raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
            return OrgPricingPreferencesResponse(
                default_pricing_region=org.default_pricing_region,
                default_atlas_source=org.default_atlas_source,
            )

    @router.patch("/pricing-preferences", response_model=OrgPricingPreferencesResponse)
    def update_pricing_preferences(
        body: OrgPricingPreferencesUpdateRequest,
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> OrgPricingPreferencesResponse:
        """PATCH /api/v1/org/pricing-preferences (422 invalid region; null clears)."""
        with session_factory() as session:
            org = session.scalar(
                select(Organization).where(Organization.id == uuid.UUID(str(org_id)))
            )
            if org is None:
                raise HTTPException(status_code=404, detail="Organisation nicht gefunden.")
            if "default_pricing_region" in body.model_fields_set:
                org.default_pricing_region = body.default_pricing_region
            if "default_atlas_source" in body.model_fields_set:
                org.default_atlas_source = body.default_atlas_source
            session.commit()
            return OrgPricingPreferencesResponse(
                default_pricing_region=org.default_pricing_region,
                default_atlas_source=org.default_atlas_source,
            )

    return router


def create_org_skills_consent_router(
    session_factory: Callable[[], Any] | None = None,
) -> APIRouter:
    """Build the Skills-Karten consent router (org-level data-sharing consent).

    Same posture as :func:`create_org_market_router`: the PRIVILEGED session
    factory owns the org-scoped ``org_consents`` row (the org settings
    pattern — RLS still guards the tenant boundary at the database level).

    Endpoints (the acting org is the session's own tenant):

        GET  /api/v1/org/skills-consent           404 when never consented
        PUT  /api/v1/org/skills-consent           grant / re-grant (ADMIN ONLY)
        POST /api/v1/org/skills-consent/revoke    revoke (ADMIN ONLY)

    Every mutation writes an ``audit_log`` entry (P2 — the consent is a
    document with a trail, not a silent flag). Grant semantics are UPSERT on
    (org, kind='skills_cards'): re-granting after a revocation re-activates
    the same row with a fresh ``obtained_at`` and the new trade scope. The
    card rebuild job reads only GRANTED rows, so a revoked org drops out of
    the next rebuild automatically.
    """
    if session_factory is None:
        from core.persistence.config import session_factory as _sf

        session_factory = _sf()
    router = APIRouter(prefix="/api/v1/org", tags=["org"])

    def _audit(session: Any, org_id: str, summary: str) -> None:
        """One audit_log row per consent mutation (committed with it)."""
        from db.models import AuditLog
        from db.models.enums import AuditEvent, AuditRole

        session.add(
            AuditLog(
                org_id=uuid.UUID(str(org_id)),
                task_id="skills-consent",
                agent_id="certus-api",
                model="certus-api",
                role=AuditRole.INTEGRATOR,
                event=AuditEvent.PROGRESS,
                summary=summary,
            )
        )

    def _load(session: Any, org_id: str) -> OrgConsent | None:
        return session.scalar(
            select(OrgConsent).where(
                OrgConsent.org_id == uuid.UUID(str(org_id)),
                OrgConsent.kind == CONSENT_KIND_SKILLS_CARDS,
            )
        )

    @router.get("/skills-consent", response_model=SkillsConsentResponse)
    def read_skills_consent(
        _user: Any | None = Depends(auth_guard),
        org_id: str = Depends(get_tenant_id),
    ) -> SkillsConsentResponse:
        """GET /api/v1/org/skills-consent - this org's Skills-Karten consent."""
        with session_factory() as session:
            consent = _load(session, org_id)
            if consent is None:
                raise HTTPException(status_code=404, detail="Noch keine Einwilligung erteilt.")
            return _consent_response(consent)

    @router.put("/skills-consent", response_model=SkillsConsentResponse)
    def grant_skills_consent(
        body: SkillsConsentGrantRequest,
        _user: Any | None = Depends(require_role("admin")),
        org_id: str = Depends(get_tenant_id),
    ) -> SkillsConsentResponse:
        """PUT /api/v1/org/skills-consent - grant the data-sharing consent.

        ADMIN ONLY: the consent contributes the WHOLE organisation's price
        data for the listed Gewerke to the anonymized cross-client cards —
        the same weight class as the market switch (W4-F).
        """
        trades = _validate_trades(body.trades)
        with session_factory() as session:
            consent = _load(session, org_id)
            if consent is None:
                consent = OrgConsent(
                    org_id=uuid.UUID(str(org_id)),
                    kind=CONSENT_KIND_SKILLS_CARDS,
                    scope_trades=trades,
                    consent_doc_ref=body.consent_doc_ref,
                    note=body.note,
                )
                session.add(consent)
            else:
                consent.status = ConsentStatus.GRANTED
                consent.scope_trades = trades
                consent.obtained_at = utc_now()
                consent.revoked_at = None
                consent.consent_doc_ref = body.consent_doc_ref
                consent.note = body.note
            _audit(
                session,
                org_id,
                f"Skills-Karten consent GRANTED by admin for trades: {', '.join(trades)}",
            )
            session.commit()
            session.refresh(consent)
            return _consent_response(consent)

    @router.post("/skills-consent/revoke", response_model=SkillsConsentResponse)
    def revoke_skills_consent(
        body: SkillsConsentRevokeRequest,
        _user: Any | None = Depends(require_role("admin")),
        org_id: str = Depends(get_tenant_id),
    ) -> SkillsConsentResponse:
        """POST /api/v1/org/skills-consent/revoke - revoke (404 when none)."""
        with session_factory() as session:
            consent = _load(session, org_id)
            if consent is None:
                raise HTTPException(status_code=404, detail="Noch keine Einwilligung erteilt.")
            consent.status = ConsentStatus.REVOKED
            consent.revoked_at = utc_now()
            consent.note = body.note or consent.note
            _audit(session, org_id, "Skills-Karten consent REVOKED by admin")
            session.commit()
            session.refresh(consent)
            return _consent_response(consent)

    def _consent_response(consent: OrgConsent) -> SkillsConsentResponse:
        return SkillsConsentResponse(
            status=consent.status.value,
            trades=list(consent.scope_trades),
            obtained_at=consent.obtained_at.isoformat(),
            revoked_at=consent.revoked_at.isoformat() if consent.revoked_at else None,
            consent_doc_ref=consent.consent_doc_ref,
            note=consent.note,
        )

    return router


def _validate_trades(trades: list[str]) -> list[str]:
    """Canonical Trade values only — a 422 names every invalid entry."""
    invalid = [t for t in trades if not _is_canonical_trade(t)]
    if invalid:
        raise HTTPException(
            status_code=422,
            detail={
                "message": "Unknown Gewerk — trades must be canonical Trade values",
                "invalid": invalid,
                "valid": [t.value for t in Trade],
            },
        )
    return sorted(set(trades))


def _is_canonical_trade(value: str) -> bool:
    try:
        Trade(value)
    except ValueError:
        return False
    return True
