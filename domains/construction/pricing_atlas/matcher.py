"""Atlas matcher (Wave 1): query text -> best ``AtlasMatch`` or None.

Strategy, in order (documented per the Wave 1 spec):

(a) Exact code: when the query looks like an atlas code (``EX-020-01`` or
    dotted digits like ``12.3.45``),
    a hit in the code index scores 1.0 — the code is authoritative, no unit
    penalty applies. A code-shaped query with no hit falls through.
(b) Semantic: cosine between ``embed_text`` vectors (the vault's hashed
    bag-of-tokens stub, 384-dim). Entry embeddings are computed lazily and
    cached module-level (keyed by code+text), so repeated matches skip
    re-embedding the atlas.
(c) Token-overlap fallback: Jaccard on normalized German tokens. The final
    candidate score is ``max(semantic, jaccard)`` — semantic leads, the
    lexical leg rescues short exact-term queries the hashed embedding
    under-scores.

Threshold default 0.45: the hashed embedding produces lower cosines than
rapidfuzz ratios (sparse vectors over few tokens), so the bar sits well
below the vault retrieval fast-path (SIM_HIGH = 0.75) and above the ~0.1
noise floor of unrelated positions. Tune via ``threshold=`` per call.

Unit handling: units are normalized through the shared registry
(``parser_onlv.extensions.unit_conversion``) plus a small atlas-local alias
table for holding-period units the registry does not know (StWo/StMt/mMt,
``St`` -> ``Stk``). When the query names a unit that differs from the
candidate's unit, the score is penalized by 0.1 (the caller flags the unit
mismatch — we still return the match rather than dropping it).

Region: entries outside the requested region are skipped — a region-gated
lookup, never a guess across markets.
"""

from __future__ import annotations

import re

from domains.construction.parser_onlv.extensions.unit_conversion import normalize_unit
from domains.construction.pricing_atlas.loader import AtlasEntry
from domains.construction.pricing_atlas.price_range import price_range
from domains.construction.vault import cosine, embed_text
from spec.contracts.pricing_reference import AtlasMatch, Components

#: Score at or above this counts as a match (semantic cosines run low).
DEFAULT_THRESHOLD = 0.45

#: Score subtracted when query unit != entry unit (caller flags the mismatch).
UNIT_MISMATCH_PENALTY = 0.1

_CODE_RE = re.compile(r"^(?:\d{1,4}(?:\.\d{1,3}){1,4}|[A-Z]{2,4}(?:-\d{1,4}){1,4})$")
_TOKEN_RE = re.compile(r"[a-z0-9]+")
_UMLAUTS = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})

#: Atlas spellings the shared unit registry does not know. Holding-period
#: units (Stueck-Woche/Monat, m/Monat) stay distinct from each other; ``St``
#: maps onto the registry's ``Stk`` so piece-count spellings compare equal.
ATLAS_UNIT_ALIASES: dict[str, str] = {
    "st": "stk",
    "stwo": "stwo",
    "stmt": "stmt",
    "mmt": "mmt",
}

#: Module-level embedding cache: (atlas_code, position_text) -> vector.
_EMBED_CACHE: dict[tuple[str, str], list[float]] = {}


def normalize_german(text: str) -> list[str]:
    """Normalized German tokens: lowercase, umlauts folded, punctuation gone."""
    return _TOKEN_RE.findall(text.lower().translate(_UMLAUTS))


def normalize_atlas_unit(unit: str) -> str:
    """Canonical unit via the shared registry, atlas aliases for the rest."""
    canonical = normalize_unit(unit)
    if canonical is not None:
        return canonical
    key = unit.strip().lower()
    return ATLAS_UNIT_ALIASES.get(key, key)


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def _entry_embedding(entry: AtlasEntry) -> list[float]:
    key = (entry.atlas_code, entry.position_text)
    vector = _EMBED_CACHE.get(key)
    if vector is None:
        vector = embed_text(entry.position_text)
        _EMBED_CACHE[key] = vector
    return vector


class AtlasMatcher:
    """Match an LV position text against the atlas (region-gated)."""

    def __init__(self, entries: list[AtlasEntry], *, threshold: float = DEFAULT_THRESHOLD) -> None:
        self._entries = entries
        self._by_code = {entry.atlas_code: entry for entry in entries}
        self._threshold = threshold

    def match(
        self,
        query_text: str,
        *,
        unit: str | None = None,
        region: str = "DE",
        threshold: float | None = None,
    ) -> AtlasMatch | None:
        """Best atlas match for ``query_text`` at/above threshold, else None."""
        bar = self._threshold if threshold is None else threshold
        query = (query_text or "").strip()
        if not query:
            return None

        # (a) exact atlas_code — authoritative when the query IS a code.
        code_candidate = query.replace(" ", "")
        if _CODE_RE.fullmatch(code_candidate):
            entry = self._by_code.get(code_candidate)
            if entry is not None and entry.region == region:
                return self._to_match(entry, 1.0)

        # (b)+(c) semantic lead, token-overlap fallback, region-gated.
        query_embedding = embed_text(query)
        query_tokens = set(normalize_german(query))
        query_unit = normalize_atlas_unit(unit) if unit else None
        best: tuple[AtlasEntry, float] | None = None
        for entry in self._entries:
            if entry.region != region:
                continue
            semantic = cosine(query_embedding, _entry_embedding(entry))
            lexical = _jaccard(query_tokens, set(normalize_german(entry.position_text)))
            score = max(semantic, lexical)
            if query_unit is not None and query_unit != normalize_atlas_unit(entry.unit):
                score = max(0.0, score - UNIT_MISMATCH_PENALTY)
            if best is None or score > best[1]:
                best = (entry, score)
        if best is None or best[1] < bar:
            return None
        return self._to_match(best[0], best[1])

    def _to_match(self, entry: AtlasEntry, score: float) -> AtlasMatch:
        components: Components | None = None
        if entry.labor is not None or entry.material is not None or entry.equipment is not None:
            components = Components(
                labor=entry.labor,
                material=entry.material,
                equipment=entry.equipment,
                total=entry.price_mid,
            )
        return AtlasMatch(
            atlas_code=entry.atlas_code,
            position_text=entry.position_text,
            unit=entry.unit,
            region=entry.region,
            source=entry.source,
            price_date=entry.price_date,
            confidence=entry.confidence.lower(),
            price_range=price_range(entry),
            components=components,
            match_score=round(score, 4),
        )


__all__ = [
    "ATLAS_UNIT_ALIASES",
    "DEFAULT_THRESHOLD",
    "UNIT_MISMATCH_PENALTY",
    "AtlasMatcher",
    "normalize_atlas_unit",
    "normalize_german",
]
