"""Wave-1 wiring service for the packaged pricing references.

The pricing engine (``pricing_agent``), the D9 cold-start resolver and the
T07 rulebook all need the SAME two things: the default atlas matcher over the
packaged example fixture (built once per process) and the valorized
``AtlasMatch`` (Baupreisindex, same convention as the
``GET /pricing/atlas/lookup`` API: valorized to TODAY, ``price_date`` stays
the original reference date).

Wave-1 scope: the packaged fixture is the reference corpus. DB-backed
matching (``pricing_atlas`` table) is a documented follow-up; the region gate
keeps lookups honest — a region with no entries simply yields no match.
"""

from __future__ import annotations

import logging
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from functools import lru_cache

from domains.construction.pricing_atlas.loader import AtlasEntry, AtlasLoader
from domains.construction.pricing_atlas.matcher import AtlasMatcher
from domains.construction.pricing_atlas.seeder import valorize_range
from spec.contracts.pricing_reference import AtlasMatch, AtlasRange

logger = logging.getLogger(__name__)

_CENT = Decimal("0.01")

#: Org market ("de"|"at") -> atlas region; unknown falls back "DE"
#: (same mapping as app.api.routes_pricing_reference._MARKET_TO_REGION).
_MARKET_TO_REGION = {"de": "DE", "at": "AT"}
_DEFAULT_REGION = "DE"


def region_from_market(market: str) -> str:
    """Org market ("de"|"at") -> atlas region; unknown -> "DE"."""
    return _MARKET_TO_REGION.get((market or "").strip().lower(), _DEFAULT_REGION)


@lru_cache(maxsize=1)
def default_atlas_entries() -> tuple[AtlasEntry, ...]:
    """The shared atlas entries (packaged example fixture, read-only)."""
    return tuple(AtlasLoader().load_fixture())


@lru_cache(maxsize=1)
def default_atlas_matcher() -> AtlasMatcher:
    """The shared atlas matcher over :func:`default_atlas_entries`."""
    return AtlasMatcher(list(default_atlas_entries()))


def valorize_match(match: AtlasMatch, *, as_of: date | None = None) -> AtlasMatch:
    """Replace ``price_range`` with the Baupreisindex-valorized range.

    The matcher returns the contract only, so the backing entry is re-found
    by (atlas_code, region) from the same fixture corpus (codes unique per
    region) — identical to the /pricing/atlas/lookup endpoint.
    """
    entry = next(
        entry
        for entry in default_atlas_entries()
        if entry.atlas_code == match.atlas_code and entry.region == match.region
    )
    low, mid, high = valorize_range(entry, as_of=as_of)
    quantized = AtlasRange(
        low=low.quantize(_CENT, rounding=ROUND_HALF_UP),
        mid=mid.quantize(_CENT, rounding=ROUND_HALF_UP),
        high=high.quantize(_CENT, rounding=ROUND_HALF_UP),
    )
    return match.model_copy(update={"price_range": quantized})


__all__ = [
    "default_atlas_entries",
    "default_atlas_matcher",
    "region_from_market",
    "valorize_match",
]
