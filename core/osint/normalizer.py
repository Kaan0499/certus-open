"""Name normalization for entity resolution.

The goal: two spellings of the same company reduce to the same key so the
matcher can compare them reliably.

- lowercase + strip punctuation/whitespace
- umlauts are transliterated (ae/oe/ue/ss) so "Müller" == "Mueller"
- legal suffixes are removed FOR COMPARISON (kept in display names)
- common prefixes ("Firma", "Unternehmen") are dropped
- common abbreviations are expanded ("Ges." -> "Gesellschaft", "u." -> "und")
"""

from __future__ import annotations

import re

# Legal-form suffixes, longest first so "gesellschaft m.b.h." is stripped
# before its shorter components. Every form is the umlaut-normalized lower
# case string (with punctuation already collapsed to spaces).
LEGAL_SUFFIXES = [
    "gesellschaft mit beschraenkter haftung",
    "gesellschaft m.b.h.",
    "gesellschaft mbh",
    "gmbh & co kg",
    "gmbh & co og",
    "gmbh & co. kg",
    "gmbh & co. og",
    "gmbh und co kg",
    "gmbh & co",
    "gmbh & co kgaa",
    "gmbh und co",
    "aktiengesellschaft",
    "gesellschaft m b h",
    "gmbh",
    "mbh",
    "m.b.h.",
    "ges.m.b.h.",
    "gesmbh",
    "kommanditgesellschaft",
    "kgaa",
    "kg",
    "og",
    "offene gesellschaft",
    "e.gen.",
    "egen",
    "genossenschaft",
    "e.u.",
    "eingetragener unternehmer",
    "eu",
    "se",
    "ag",
    "& co kg",
    "& co og",
    "& co.",
    "& co",
    "co kg",
    "co og",
]

#: Common prefixes dropped for comparison.
PREFIXES = ["firma", "unternehmen"]

#: Abbreviation -> expansion (applied BEFORE punctuation collapse and suffix
#: stripping). NOTE: "&" maps to "und" so that "GmbH & Co KG" becomes
#: "gmbh und co kg" - which is a single suffix entry. Expanding "gmbh & co"
#: itself would double the suffix, so it is deliberately NOT in this map.
ABBREVIATIONS = {
    "&": "und",
    "ges.": "gesellschaft",
    "gmbh": "gmbh",  # identity; removed as a suffix anyway
    "m.b.h.": "gmbh",
    "u.": "und",
    "str.": "strasse",
    "fa.": "firma",
}

_UMLAUT_MAP = {
    "ä": "ae",
    "ö": "oe",
    "ü": "ue",
    "ß": "ss",
    "Ä": "AE",
    "Ö": "OE",
    "Ü": "UE",
    "é": "e",
    "è": "e",
    "ê": "e",
    "à": "a",
    "á": "a",
    "î": "i",
    "ô": "o",
}

_PUNCT_RE = re.compile(r"[^a-z0-9]+")
_WS_RE = re.compile(r"\s+")


def transliterate(text: str) -> str:
    """Lowercase and map umlauts/accents to ASCII-ish digraphs."""
    out = []
    for ch in text.lower():
        out.append(_UMLAUT_MAP.get(ch, ch))
    return "".join(out)


def _expand_abbreviations(text: str) -> str:
    for abbr, full in ABBREVIATIONS.items():
        text = text.replace(abbr, full)
    return text


def strip_legal_suffix(name: str) -> str:
    """Remove a trailing legal-form suffix if present (comparison only).

    Input may be in any case; the returned comparison form is lowercase.
    """
    lower = name.strip().lower()
    while True:
        stripped = lower
        for suffix in LEGAL_SUFFIXES:
            if lower == suffix:
                return ""
            if lower.endswith(" " + suffix):
                lower = lower[: -(len(suffix) + 1)].strip()
                break
        if lower == stripped:
            return lower
    return lower


def normalize_name(name: str) -> str:
    """Reduce a raw company name to its comparison key.

    Display names keep their original spelling; this key exists only for
    matching. Returns "" for empty/meaningless names (callers must skip).
    """
    if not name:
        return ""
    text = transliterate(name)
    text = _expand_abbreviations(text)
    text = _PUNCT_RE.sub(" ", text)
    text = _WS_RE.sub(" ", text).strip()
    text = strip_legal_suffix(text)
    # Drop leading prefixes.
    for prefix in PREFIXES:
        if text.startswith(prefix + " "):
            text = text[len(prefix) + 1 :].strip()
            break
    return _WS_RE.sub(" ", text).strip()


def tokens(name: str) -> list[str]:
    """The normalized tokens of a name (for token-overlap matching)."""
    return [t for t in normalize_name(name).split(" ") if t]


__all__ = [
    "ABBREVIATIONS",
    "LEGAL_SUFFIXES",
    "PREFIXES",
    "normalize_name",
    "strip_legal_suffix",
    "tokens",
    "transliterate",
]
