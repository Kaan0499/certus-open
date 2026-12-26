"""Fuzzy name matching between normalized company names.

Confidence tiers (must never auto-merge below 0.7):

- exact match after normalization            -> 1.0
- Levenshtein distance <= 2 (rapidfuzz)      -> 0.9
- token-overlap (same words, any order)      -> 0.8
- prefix match (one name starts the other)   -> 0.7
- near miss (Jaccard token overlap >= 0.5)   -> 0.5..<0.7 (NOT auto-resolved)
- anything below                              -> None (no relation)

The near-miss band exists so the resolver can flag ambiguous names for manual
review instead of either merging them or inventing a duplicate entity.
Tiers are checked highest-confidence-first: when more than one applies the
higher confidence wins.

Uses rapidfuzz (C-accelerated) for the edit-distance tier. All comparisons
happen on :func:`core.osint.normalizer.normalize_name` keys.
"""

from __future__ import annotations

from rapidfuzz.distance import Levenshtein

from core.osint.normalizer import normalize_name, tokens

#: Minimum confidence for an automatic link. Below this: unresolved.
AUTO_RESOLVE_THRESHOLD = 0.7
#: Minimum Jaccard overlap for a "near miss" (candidate worth manual review).
NEAR_MISS_THRESHOLD = 0.5


def _token_overlap(a: list[str], b: list[str]) -> bool:
    """Same words in a different order.

    Requires at least one shared non-trivial token and that one token set is
    a subset of the other (identical word bags, order ignored).
    """
    if not a or not b:
        return False
    set_a, set_b = set(a), set(b)
    if not (set_a & set_b):
        return False
    return set_a <= set_b or set_b <= set_a


def _jaccard(a: list[str], b: list[str]) -> float | None:
    """Jaccard similarity of two normalized token sets (partial overlap).

    Returns a score in [NEAR_MISS_THRESHOLD, 1.0) when the names share some
    but not all words (used for the near-miss band), else None. Identical
    word bags are handled by the token-overlap tier, so this only fires for
    PARTIAL overlaps (each name has at least one unique word).
    """
    if not a or not b:
        return None
    set_a, set_b = set(a), set(b)
    if not (set_a & set_b):
        return None
    if set_a <= set_b or set_b <= set_a:
        return None  # full bag overlap -> token-overlap tier handles it
    overlap = len(set_a & set_b) / len(set_a | set_b)
    if overlap >= NEAR_MISS_THRESHOLD:
        return round(overlap, 2)
    return None


def match_names(raw_a: str, raw_b: str) -> float | None:
    """Return the confidence (0..1) that two raw names denote the same company.

    Returns ``None`` when confidence < 0.7 (do NOT auto-resolve).
    """
    key_a = normalize_name(raw_a)
    key_b = normalize_name(raw_b)
    if not key_a or not key_b:
        return None

    # Exact (after normalization incl. suffix stripping) -> 1.0
    if key_a == key_b:
        return 1.0

    tok_a, tok_b = tokens(raw_a), tokens(raw_b)

    # Levenshtein <= 2 on the normalized key -> 0.9 (highest non-exact tier,
    # so check before token-overlap/prefix). Length guard: two tiny keys
    # (e.g. "a" vs "b", distance 1) carry almost no identity and must NOT
    # merge; only treat >= 4 chars as meaningful.
    max_len = max(len(key_a), len(key_b))
    distance = Levenshtein.distance(key_a, key_b)
    if distance <= 2 and max_len >= 4:
        return 0.9

    # Token-overlap -> 0.8 (same words, order unimportant)
    if _token_overlap(tok_a, tok_b):
        return 0.8

    # Prefix: one key is a prefix of the other (e.g. "Nordbag" vs "Nordbagbau").
    # Only when the shorter key is meaningful (>= 4 chars) to avoid merging
    # single-letter names.
    shorter, longer = sorted((key_a, key_b), key=len)
    if len(shorter) >= 4 and longer.startswith(shorter):
        return 0.7

    return None


def near_miss_score(raw_a: str, raw_b: str) -> float | None:
    """Continuous similarity including the near-miss band (0.5..<0.7).

    Returns the auto-resolve tier score when one applies, else the Jaccard
    near-miss score, else ``None``. Used by the resolver to distinguish
    "near miss -> manual review" from "no relation -> new entity".
    """
    auto = match_names(raw_a, raw_b)
    if auto is not None:
        return auto
    return _jaccard(tokens(raw_a), tokens(raw_b))


def best_match_with_score(
    raw_name: str,
    candidates: list[str],
) -> tuple[str | None, float | None]:
    """Best candidate + raw confidence, including the near-miss band.

    The resolver uses this to distinguish:
    - ``score >= 0.7``                       -> link (auto-resolve)
    - ``NEAR_MISS_THRESHOLD <= score < 0.7`` -> unresolved (manual review)
    - no candidate / ``score < NEAR_MISS``   -> new entity (no near-miss)
    """
    best: str | None = None
    best_score: float | None = None
    for candidate in candidates:
        score = near_miss_score(raw_name, candidate)
        if score is None:
            continue
        if best_score is None or score > best_score:
            best = candidate
            best_score = score
    if best_score is not None and best_score >= NEAR_MISS_THRESHOLD:
        return best, best_score
    return None, None


__all__ = [
    "AUTO_RESOLVE_THRESHOLD",
    "NEAR_MISS_THRESHOLD",
    "best_match_with_score",
    "match_names",
    "near_miss_score",
]
