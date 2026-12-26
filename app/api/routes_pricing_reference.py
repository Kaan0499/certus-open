"""Pricing-reference API (Wave 1): atlas lookup, standard-text suggestions, bottom-up validation.

    from app.api.routes_pricing_reference import create_pricing_reference_router
    app.include_router(create_pricing_reference_router())

Read-only reference lookups over the packaged example fixtures (price atlas,
standard texts, bottom-up Kalkulation): the matchers work from the fixture
directly - no DB rows are read or written here. Every request resolves the
acting org via ``get_tenant_id`` (tenant-scoped like the pricing engine
router); the org's pricing preferences (plan §3.2) select the DEFAULT atlas
region via ``get_pricing_region`` (``default_pricing_region`` when set, else
market-derived: "de" -> "DE", "at" -> "AT", unknown -> "DE"). Region params
travel case-insensitive and are normalized uppercase; valid values are
DE | AT | BY.
"""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.organizations import get_pricing_region
from db.models import SkillsCard
from domains.construction.kalkulation import KalkulationValidator
from domains.construction.pricing_atlas import (
    AtlasEntry,
    AtlasLoader,
    AtlasMatcher,
    valorize_range,
)
from domains.construction.stlb import StlbNormalizer
from spec.contracts.pricing_reference import (
    AtlasMatch,
    AtlasRange,
    BottomUpValidation,
    StlbSuggestion,
)

from .deps import get_session, get_tenant_id
from .schemas_org import SkillsCardResponse

#: Valid atlas region values (case-insensitive in, uppercase out).
_VALID_REGIONS = ("DE", "AT", "BY")

_CENT = Decimal("0.01")


def _normalize_region(region: str | None) -> str | None:
    """``DE|AT|BY`` case-insensitive -> uppercase; None passes; other -> 422."""
    if region is None:
        return None
    candidate = region.strip().upper()
    if candidate not in _VALID_REGIONS:
        raise HTTPException(
            status_code=422,
            detail=f"region must be one of {', '.join(_VALID_REGIONS)} (case-insensitive)",
        )
    return candidate


def _require_text(value: str | None) -> str:
    """Blank/missing position text is a 422 (validation, not 500)."""
    if value is None or not value.strip():
        raise HTTPException(status_code=422, detail="text must not be blank")
    return value


@lru_cache(maxsize=1)
def _atlas_entries() -> tuple[AtlasEntry, ...]:
    """The shared atlas entries (packaged example fixture, read-only)."""
    return tuple(AtlasLoader().load_fixture())


@lru_cache(maxsize=1)
def _atlas_matcher() -> AtlasMatcher:
    """The shared atlas matcher over :func:`_atlas_entries`."""
    return AtlasMatcher(list(_atlas_entries()))


@lru_cache(maxsize=1)
def _stlb_normalizer() -> StlbNormalizer:
    """The shared text normalizer over the packaged fixture."""
    return StlbNormalizer()


@lru_cache(maxsize=1)
def _kalkulation_validator() -> KalkulationValidator:
    """The shared bottom-up validator over the packaged example fixture."""
    return KalkulationValidator()


class ValidateBottomUpRequest(BaseModel):
    """Body of POST /api/v1/pricing/validate-bottom-up."""

    position_text: str = Field(..., min_length=1, max_length=2000)
    unit: str | None = Field(None, max_length=16)
    suggested_price: Decimal
    region: str | None = Field(None, max_length=4)


def create_pricing_reference_router() -> APIRouter:
    """Build the pricing-reference router (org-scoped per request)."""
    router = APIRouter(prefix="/api/v1", tags=["pricing"])

    @router.get("/pricing/stlb/suggest", response_model=list[StlbSuggestion])
    def stlb_suggest(
        text: str = Query(..., description="LV position text"),
        threshold: float = Query(0.85, ge=0.0, le=1.0),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> list[StlbSuggestion]:
        """GET /api/v1/pricing/stlb/suggest - strict canonical text suggestion.

        One suggestion at score >= ``threshold`` (default: the 0.85 strict
        gate), else an empty list. SUGGESTION only - the caller text is never
        rewritten; the human-confirm flow decides.
        """
        _require_text(text)
        suggestion = _stlb_normalizer().suggest_canonical(text, threshold=threshold)
        return [suggestion] if suggestion is not None else []

    @router.get("/pricing/atlas/lookup", response_model=AtlasMatch)
    def atlas_lookup(
        text: str = Query(..., description="LV position text"),
        unit: str | None = Query(None, max_length=16),
        region: str | None = Query(None, max_length=4),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> AtlasMatch:
        """GET /api/v1/pricing/atlas/lookup - best atlas reference match.

        ``region`` optional: default resolves via the org's pricing
        preferences (``default_pricing_region`` when set, else market-derived
        "de" -> "DE", "at" -> "AT", unknown -> "DE"). The matched price
        range is valorized to TODAY (Baupreisindex) before responding;
        ``price_date`` stays the ORIGINAL reference date. The matcher returns
        the contract only, so the backing entry is re-found by code+region
        (region-gated fixture, codes unique) to valorize its range.
        """
        _require_text(text)
        match = _atlas_matcher().match(
            text,
            unit=unit,
            region=_normalize_region(region) or get_pricing_region(org_id, session),
        )
        if match is None:
            raise HTTPException(status_code=404, detail="Keine Atlas-Referenz für diese Position")
        entry = next(
            entry
            for entry in _atlas_entries()
            if entry.atlas_code == match.atlas_code and entry.region == match.region
        )
        low, mid, high = valorize_range(entry)
        return match.model_copy(
            update={
                "price_range": AtlasRange(
                    low=low.quantize(_CENT, rounding=ROUND_HALF_UP),
                    mid=mid.quantize(_CENT, rounding=ROUND_HALF_UP),
                    high=high.quantize(_CENT, rounding=ROUND_HALF_UP),
                )
            }
        )

    @router.post("/pricing/validate-bottom-up", response_model=BottomUpValidation)
    def validate_bottom_up(
        body: ValidateBottomUpRequest,
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> BottomUpValidation:
        """POST /api/v1/pricing/validate-bottom-up - soft bottom-up price check.

        Reconstructs the unit price from the reference rates + Zuschlag,
        valorizes to today and compares with ``suggested_price``: OK within
        20 % deviation, REVIEW beyond - never a hard KO; absence of a
        reference is a harmless OK pass (the human decides, pricing is a
        gated human-confirmed flow).

        ``region`` is accepted and ignored for now: the validator is
        region-agnostic (German reference data only). The field is validated
        and travels for the later multi-region validator wiring.
        """
        _normalize_region(body.region)
        return _kalkulation_validator().validate(
            body.suggested_price, body.position_text, unit=body.unit
        )

    @router.get("/pricing/skills-cards", response_model=list[SkillsCardResponse])
    def skills_cards(
        trade: str | None = Query(None, description="Filter by canonical Trade value"),
        session: Session = Depends(get_session),
        org_id: str = Depends(get_tenant_id),
    ) -> list[SkillsCardResponse]:
        """GET /api/v1/pricing/skills-cards - the anonymized per-trade price cards.

        GLOBAL reference data (no org scoping — that is the point of the
        consent: consented client data becomes anonymized cross-client
        knowledge readable by every authenticated org). A card exists only
        above the k-anonymity guards (>= 2 contributing orgs, >= 8 samples)
        and carries no identifying data by construction (see the
        skills_cards builder). Prices are 2dp strings - never floats.
        """
        stmt = select(SkillsCard).order_by(SkillsCard.trade, SkillsCard.unit)
        if trade is not None:
            stmt = stmt.where(SkillsCard.trade == trade)
        return [
            SkillsCardResponse(
                trade=card.trade,
                unit=card.unit,
                sample_size=card.sample_size,
                org_count=card.org_count,
                price_low=str(card.price_low),
                price_mid=str(card.price_mid),
                price_high=str(card.price_high),
                date_from=card.date_from.isoformat(),
                date_to=card.date_to.isoformat(),
            )
            for card in session.scalars(stmt).all()
        ]

    return router
