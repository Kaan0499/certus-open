"""Synonym normalization for ÖNORM A 2063 position short-texts (Wave 2a).

Error class "wording variants": two authors spell the same trade item
differently ("Betonwand" vs "Wand aus Beton", "inkl." vs "inklusive",
"Malerarbeiten" vs "Anstricharbeiten"). This module provides ONE canonical
form per curated German construction term so the supplier-match / reconcile /
scorer layers can compare position short-texts without caring about the
author's wording.

``normalize_position_text`` is a pure, deterministic, IDEMPOTENT string
normalizer:

* lowercases and collapses whitespace,
* expands curated synonym variants to their canonical term (longest variant
  wins, word-boundary anchored — a variant is never replaced inside a
  compound such as "Containerstellung"),
* strips punctuation EXCEPT everything inside a number token: German comma
  decimals ("25,5"), thousands dots ("1.000") and strength grades
  ("C30/37") are preserved verbatim — numbers are NEVER touched,
* iterates variant replacement to a fixed point (bounded) so
  ``normalize(normalize(x)) == normalize(x)`` holds by construction.

The table is deliberately CURATED and small (same discipline as the WS-5
``extensions/synonyms.py`` retrieval seed): every group must be defensible
to a construction expert. Canonical terms never appear in any variant list
(acyclic by construction), which keeps the fixed point stable.

This is a pure ADDITIVE helper: the parsed ``Position`` contract shape is
unchanged; downstream matching layers opt in by normalizing both sides of a
comparison. The ``apply_stlb`` flag of ``normalize_position_text`` is an
additional opt-in (default off) that chains the STLB canonical-text layer
(``stlb_canonical``) after the fixed-point replacement.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

#: Curated canonical term -> common author variants. Variants are matched
#: AFTER lowercasing and punctuation stripping, so spell them lowercase and
#: punctuation-free ("inkl" for "inkl.", "u" for "u.").
SYNONYM_TABLE: Final[Mapping[str, tuple[str, ...]]] = MappingProxyType(
    {
        # -- Abkürzungen (abbreviation expansions) ---------------------------
        "und": ("u",),
        "beziehungsweise": ("bzw",),
        "inklusive": ("inkl",),
        "eventuell": ("evtl",),
        "gegebenenfalls": ("ggf",),
        "circa": ("ca",),
        "mindestens": ("mind",),
        # -- Fachbegriffe (trade wording variants) ---------------------------
        "betonwand": ("wand aus beton", "wand in beton"),
        "malerarbeiten": ("anstricharbeiten", "anstrich und malerarbeiten"),
        "beton": ("fertigbeton", "transportbeton"),
        "bodenaushub": ("aushub", "erde"),
        "abbruch": ("rückbau", "demontage"),
        "entsorgung": ("abfuhr", "abtransport"),
        "container": ("mulde", "absetzcontainer"),
        "gerüst": ("arbeitsgerüst", "fassadengerüst"),
        "asphalt": ("ausbauasphalt", "fräsgut"),
        # -- Common masonry terms --------------------------------------------
        # The variants are author spellings that collapse onto one everyday term. Compounds are never rewritten
        # ("Mauerziegel" keeps its "Mauer").
        "mauerwerk": ("mauer", "ziegelmauerwerk"),
        "schlitzen": ("schlitze", "schlitzarbeiten"),
        "verzahnung": ("verzahnen",),
    }
)

#: Longest-variant-first replacement plan (compiled once at import): the
#: phrase "anstrich und malerarbeiten" must win before the bare token
#: "und" rewrite could split it into "anstrich und malerarbeiten" pieces.
_PAIRS: list[tuple[str, str]] = [
    (variant, canonical) for canonical, variants in SYNONYM_TABLE.items() for variant in variants
]
_PAIRS.sort(key=lambda pair: len(pair[0]), reverse=True)
_REPLACEMENTS: Final[tuple[tuple[re.Pattern[str], str], ...]] = tuple(
    (re.compile(rf"\b{re.escape(variant)}\b"), canonical) for variant, canonical in _PAIRS
)

#: A number token: digits with German decimal comma / thousands dot and/or a
#: strength-grade slash ("25", "25,5", "1.000", "30/37"). Masked before any
#: punctuation work and restored verbatim — numbers are never touched.
_NUMBER_TOKEN: Final[re.Pattern[str]] = re.compile(r"\d+(?:[.,]\d+)*(?:/\d+)*")

#: Everything that is not a word char, whitespace, or the sentinel \x00.
#: Superscripts ("m³") are Unicode word chars and survive.
_PUNCTUATION: Final[re.Pattern[str]] = re.compile(r"[^\w\s\x00]|_")

_MAX_PASSES: Final[int] = 3

__all__ = ["SYNONYM_TABLE", "normalize_position_text"]


def normalize_position_text(text: str, *, apply_stlb: bool = False) -> str:
    """Return the canonical form of an LV position short-text.

    Deterministic and idempotent; never raises on string input. Numbers
    (German comma decimals, thousands dots, strength-grade slashes) are
    preserved verbatim.

    ``apply_stlb`` (opt-in, default False = zero behavior change for
    existing callers): when True, the fully synonym-normalized text
    additionally runs through the STLB canonical-text layer
    (``stlb_match_and_replace``, strict 0.90 gate) at the very end — a
    near-exact match of an STLB reference position returns that position's
    derived canonical wording. Without the flag NO STLB lookup happens at
    all; with the flag the result stays idempotent (the canonical wording
    matches itself, so re-normalizing is a fixed point).
    """
    if not text:
        return ""
    lowered = text.lower()
    numbers: list[str] = []

    def _protect(match: re.Match[str]) -> str:
        numbers.append(match.group(0))
        return f"\x00{len(numbers) - 1}\x00"

    masked = _NUMBER_TOKEN.sub(_protect, lowered)
    masked = " ".join(_PUNCTUATION.sub(" ", masked).split())
    for index, number in enumerate(numbers):
        masked = masked.replace(f"\x00{index}\x00", number)

    current = masked
    for _ in range(_MAX_PASSES):
        replaced = current
        for pattern, canonical in _REPLACEMENTS:
            replaced = pattern.sub(canonical, replaced)
        replaced = " ".join(replaced.split())
        if replaced == current:
            break
        current = replaced
    if not apply_stlb:
        return current
    # Opt-in STLB layer (lazy import: the parser must not depend on the stlb
    # package at import time, only when a caller actually asks for it).
    from domains.construction.parser_onlv.stlb_canonical import stlb_match_and_replace

    return stlb_match_and_replace(current)
