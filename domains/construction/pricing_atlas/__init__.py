"""Pricing-Reference Atlas (Wave 1).

The GLOBAL market-side complement to the tenant vault: curated reference
price ranges for positions an org has never priced itself (the repo ships
invented example data only). Chain: ``AtlasLoader`` (fixture/DB -> AtlasEntry) -> ``AtlasMatcher``
(query text -> AtlasMatch contract) -> ``AtlasSeeder`` (idempotent upserts
into the global ``pricing_atlas`` + org vault projection). The output shapes
come frozen from ``spec/contracts/pricing_reference.py`` (ADR-0001).
"""

from __future__ import annotations

from domains.construction.pricing_atlas.loader import AtlasEntry, AtlasLoader
from domains.construction.pricing_atlas.matcher import AtlasMatcher
from domains.construction.pricing_atlas.price_range import derive_confidence, price_range
from domains.construction.pricing_atlas.seeder import (
    AtlasSeeder,
    valorize_price,
    valorize_range,
)
from domains.construction.pricing_atlas.service import (
    default_atlas_entries,
    default_atlas_matcher,
    region_from_market,
    valorize_match,
)

__all__ = [
    "AtlasEntry",
    "AtlasLoader",
    "AtlasMatcher",
    "AtlasSeeder",
    "default_atlas_entries",
    "default_atlas_matcher",
    "derive_confidence",
    "price_range",
    "region_from_market",
    "valorize_match",
    "valorize_price",
    "valorize_range",
]
