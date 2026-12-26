"""Synonym expansion for disposal/construction position texts (WS-5).

Purpose: retrieval robustness — LV texts spell the same material/service in
many ways; `expand` appends the canonical group terms so the hybrid
retrieval's fuzzy leg (D5) and the hashed embedding (D3) see overlapping
tokens. Expansion is ADDITIVE ONLY (the original text is never mutated) and
deterministic (sorted, de-duplicated).

The groups are a minimal, verifiable seed (same discipline as the D2 seed:
no unverified domain claims — extend only with sourced synonyms).
"""

from __future__ import annotations

SYNONYM_GROUPS: dict[str, tuple[str, ...]] = {
    "bauschutt": ("bauschutt", "baustoff", "recycling-baustoff", "abbruchmaterial"),
    "abbruch": ("abbruch", "rueckbau", "demontage", "abtragen"),
    "entsorgung": ("entsorgung", "abfuhr", "abtransport", "abfahren"),
    "container": ("container", "mulde", "absetzcontainer"),
    "bodenaushub": ("bodenaushub", "aushub", "erde", "boden-stein-gemisch"),
    "asphalt": ("asphalt", "ausbauasphalt", "fraesgut"),
}

#: Precompiled lowercase term -> canonical group key.
_TERM_TO_KEY: dict[str, str] = {
    term: key for key, terms in SYNONYM_GROUPS.items() for term in terms
}


def expand(text: str, *, groups: dict[str, tuple[str, ...]] | None = None) -> str:
    """Return the text with canonical group terms appended (additive).

    A text mentioning ANY term of a group gains ALL other terms of that
    group (sorted, deduped). Terms already present are not appended twice.
    """
    tables = groups or SYNONYM_GROUPS
    haystack = text.lower()
    tokens = set(haystack.replace("-", " ").replace("ß", "ss").split())
    additions: set[str] = set()
    for terms in tables.values():
        if any(term in haystack or term in tokens for term in terms):
            additions.update(terms)
    existing = set(haystack.split())
    new_terms = sorted(t for t in additions if t not in existing)
    if not new_terms:
        return text
    return f"{text} {' '.join(new_terms)}"


__all__ = ["SYNONYM_GROUPS", "expand"]
