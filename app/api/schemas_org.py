"""Org-settings request/response models (P1d market switch, plan §3.2 prefs).

Wire shapes for GET / PATCH ``/api/v1/org/market`` and GET / PATCH
``/api/v1/org/pricing-preferences``. Markets and pricing preferences are org
SETTINGS (see core/organizations.py): ``"at"`` Austria (default) |
``"de"`` Germany; pricing region ``DE`` | ``AT`` | ``BY``. Invalid values are
a 422 at the schema boundary.
"""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator


class OrgMarketResponse(BaseModel):
    """Payload of GET / PATCH /api/v1/org/market."""

    market: str = Field(..., description='Effective market ("at" | "de")')


class OrgMarketUpdateRequest(BaseModel):
    """Body of PATCH /api/v1/org/market."""

    market: str = Field(
        ...,
        pattern=r"^(at|de)$",
        description='New market ("at" Austria | "de" Germany)',
    )


class OrgPricingPreferencesResponse(BaseModel):
    """Payload of GET / PATCH /api/v1/org/pricing-preferences."""

    default_pricing_region: str | None = Field(
        None, description='Preferred atlas region ("DE" | "AT" | "BY"); null = market-derived'
    )
    default_atlas_source: str | None = Field(
        None, description='Preferred atlas source tag; null = engine default ("EXAMPLE")'
    )


class OrgPricingPreferencesUpdateRequest(BaseModel):
    """Body of PATCH /api/v1/org/pricing-preferences.

    Merge semantics: a field NOT present in the body keeps its stored value;
    an explicit ``null`` clears it. Region and source are trimmed; the region
    is normalized uppercase before the enum pattern validates it (422 invalid).
    """

    default_pricing_region: str | None = Field(
        None,
        pattern=r"^(DE|AT|BY)$",
        description='Preferred atlas region ("DE" | "AT" | "BY"); null clears',
    )
    default_atlas_source: str | None = Field(
        None, max_length=50, description="Preferred atlas source tag; null clears"
    )

    @field_validator("default_pricing_region", mode="before")
    @classmethod
    def _normalize_region(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        candidate = value.strip().upper()
        return candidate or None

    @field_validator("default_atlas_source", mode="before")
    @classmethod
    def _trim_source(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value


class SkillsConsentResponse(BaseModel):
    """Payload of GET / PUT /api/v1/org/skills-consent (404 = no row yet)."""

    status: str = Field(..., description='"granted" | "revoked"')
    trades: list[str] = Field(..., description="Consented Gewerke (canonical Trade values)")
    obtained_at: str = Field(..., description="ISO timestamp the consent was obtained")
    revoked_at: str | None = Field(
        None, description="ISO timestamp of the revocation; null while granted"
    )
    consent_doc_ref: str | None = Field(
        None, description="Reference to the signed Einwilligung (template id)"
    )
    note: str | None = Field(None, description="Free-text note (e.g. session context)")


class SkillsConsentGrantRequest(BaseModel):
    """Body of PUT /api/v1/org/skills-consent (grant or re-grant).

    The trades are the canonical Gewerke the org contributes data for —
    validated against the Trade enum at the schema boundary (422 invalid),
    exactly the per-trade scope a written consent names.
    """

    trades: list[str] = Field(..., min_length=1, description="Canonical Trade values")
    consent_doc_ref: str | None = Field(
        None, max_length=255, description="Reference to the signed Einwilligung"
    )
    note: str | None = Field(None, description="Free-text note")


class SkillsConsentRevokeRequest(BaseModel):
    """Body of POST /api/v1/org/skills-consent/revoke."""

    note: str | None = Field(None, description="Why the consent was revoked")


class SkillsCardResponse(BaseModel):
    """One anonymized per-trade price card (GET /api/v1/pricing/skills-cards)."""

    trade: str = Field(..., description="Canonical Gewerk (Trade value)")
    unit: str = Field(..., description="Canonical unit, e.g. m3")
    sample_size: int = Field(..., ge=1, description="Contributing records")
    org_count: int = Field(..., ge=1, description="Contributing organisations (k-anonymity)")
    price_low: str = Field(..., description="P25 (EUR/unit), 2dp string")
    price_mid: str = Field(..., description="Median (EUR/unit), 2dp string")
    price_high: str = Field(..., description="P75 (EUR/unit), 2dp string")
    date_from: str = Field(..., description="Aggregate data window start (ISO date)")
    date_to: str = Field(..., description="Aggregate data window end (ISO date)")
