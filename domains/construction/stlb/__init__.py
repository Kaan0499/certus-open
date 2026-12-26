"""Standard position texts (Wave 1 of the pricing references).

A generic matcher over a small attribute grammar (dimension x value
combinations). The packaged fixture is freely INVENTED example data and
contains nothing from any published standard text catalogue; users holding a
licence for one can load their own file in the same JSON schema. From the
grammar this package derives a representative canonical description per
position, matches free LV position texts against it (German-normalized,
keyword-coverage + token-overlap + attribute-grammar bonus) and offers a
STRICT suggestion API for the parser-integration layer.

Public API:
    StlbLoader / load_fixture  -- load the seed fixture into StlbTextDefs
    StlbMatcher                -- best reference position for a text (+ score)
    StlbNormalizer             -- strict suggest_canonical gate + light normalize
    seed_reference_table       -- idempotent upsert into the global stlb_texts
"""

from __future__ import annotations

from domains.construction.stlb.loader import (
    StlbLoader,
    StlbTextDef,
    derive_canonical_description,
    load_fixture,
    seed_reference_table,
)
from domains.construction.stlb.matcher import (
    MATCHER_THRESHOLD,
    W_KEYWORD_COVERAGE,
    W_TOKEN_OVERLAP,
    StlbMatcher,
)
from domains.construction.stlb.text_normalizer import STRICT_GATE, StlbNormalizer
from spec.contracts.pricing_reference import StlbSuggestion

__all__ = [
    "MATCHER_THRESHOLD",
    "STRICT_GATE",
    "W_KEYWORD_COVERAGE",
    "W_TOKEN_OVERLAP",
    "StlbLoader",
    "StlbMatcher",
    "StlbNormalizer",
    "StlbSuggestion",
    "StlbTextDef",
    "derive_canonical_description",
    "load_fixture",
    "seed_reference_table",
]
