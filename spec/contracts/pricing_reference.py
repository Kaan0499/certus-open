"""Frozen contract additions for the pricing-reference layer (pricing_atlas / stlb / kalkulation). Additive to v0-contracts; existing modules untouched (ADR-0001)."""

from __future__ import annotations

from datetime import date
from typing import Optional

from pydantic import Field

from .base import CertusModel, Money


class Components(CertusModel):
    """Preisanteile split of a reference unit price (Lohn/Material/Gerät/Fremdleistung)."""

    labor: Optional[Money] = Field(None, description="Labour share (Lohnanteil)")
    material: Optional[Money] = Field(None, description="Material share")
    equipment: Optional[Money] = Field(None, description="Equipment share (Geräteanteil)")
    foreign_service: Optional[Money] = Field(None, description="Foreign/subcontracted service share (Fremdleistung)")
    total: Optional[Money] = Field(None, description="Sum of the priced components")


class AtlasRange(CertusModel):
    """Low/mid/high spread of a reference price for one atlas position."""

    low: Money = Field(..., description="Low reference price")
    mid: Money = Field(..., description="Mid/representative reference price")
    high: Money = Field(..., description="High reference price")


class AtlasMatch(CertusModel):
    """One matched row of the pricing atlas for an LV position, with provenance."""

    atlas_code: str = Field(..., min_length=1, description="Position code in the pricing atlas")
    position_text: str = Field(..., min_length=1, description="Position short text as printed in the atlas")
    unit: str = Field(..., min_length=1, description="Unit of measure, e.g. m, m2, STK")
    region: str = Field(..., min_length=1, description="Region the reference price is valid for")
    source: str = Field(..., min_length=1, description="Price source key, e.g. EXAMPLE")
    price_date: date = Field(..., description="Date the reference price was recorded")
    confidence: str = Field(..., min_length=1, description="Match confidence bucket, e.g. high|medium|low")
    price_range: AtlasRange = Field(..., description="Reference price spread")
    components: Optional[Components] = Field(None, description="Optional Preisanteile split")
    match_score: float = Field(..., description="Retrieval match score")


class BottomUpValidation(CertusModel):
    """Reconstruction check: does the component split rebuild the stated unit price?"""

    status: str = Field(..., min_length=1)  # "OK" | "REVIEW"
    reconstructed_price: Optional[Money] = Field(None, description="Price rebuilt from the components")
    deviation: Optional[float] = Field(None, description="Relative deviation of reconstructed vs stated price")
    components: Optional[Components] = Field(None, description="Components used for the reconstruction")
    message: Optional[str] = Field(None, description="Human-readable explanation, e.g. why REVIEW")
    source: Optional[str] = Field(None, description="Where the checked price came from")


class StlbSuggestion(CertusModel):
    """One reference position suggested for an LV position, with search keywords."""

    stlb_code: str = Field(..., min_length=1, description="Reference position code")
    description: str = Field(..., min_length=1, description="Reference position short text")
    unit: Optional[str] = Field(None, description="Unit of measure, if known")
    keywords: list[str] = Field(default_factory=list, description="Keywords the suggestion was matched on")
    match_score: float = Field(..., description="Retrieval match score")


__all__ = [
    "AtlasMatch",
    "AtlasRange",
    "BottomUpValidation",
    "Components",
    "StlbSuggestion",
]