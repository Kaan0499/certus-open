"""STLB canonical-text suggestions for position short-texts (plan §5.1).

NON-DESTRUCTIVE POSTURE: this module SUGGESTS STLB wording — it never rewrites
caller text on its own.

* ``suggest_canonical_text`` is a thin wrapper around
  ``StlbNormalizer.suggest_canonical`` (strict 0.85 gate) and returns the
  frozen ``StlbSuggestion`` contract as-is. It is for the human-confirm flow:
  a suggestion is displayed, never substituted silently.
* ``stlb_match_and_replace`` is the explicit opt-in replacement path: it
  returns the matched position's derived canonical description only when the
  matcher score clears the STRICTER 0.90 gate, and returns the input
  UNCHANGED otherwise. The higher gate exists because replacement (unlike a
  suggestion) swaps text that flows into downstream comparisons — it must be
  a near-exact match, and it is always something a caller turns on
  deliberately (``normalize_position_text(apply_stlb=True)``).

The parser layer must not hard-depend on the stlb package at import time:
``StlbNormalizer`` is imported lazily on first use and cached module-level.
Any failure (missing or corrupt fixture, offline environment) degrades to
"no suggestion" / "input unchanged" — these helpers NEVER raise.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Final

from spec.contracts.pricing_reference import StlbSuggestion

if TYPE_CHECKING:
    from domains.construction.stlb.text_normalizer import StlbNormalizer

#: Replacement gate (strict opt-in): text is only swapped for STLB wording at
#: a near-exact match. Intentionally stricter than the suggestion gate below.
_REPLACE_GATE: Final[float] = 0.90

#: Suggestion gate — mirrors StlbNormalizer.STRICT_GATE (parser-integration
#: layer value) without importing the stlb package at module import time.
_SUGGEST_GATE: Final[float] = 0.85

#: Lazy singleton: importing this module (e.g. from the parser layer) does NOT
#: touch the stlb package; the matcher (fixture load + grammar preparation) is
#: built on first use and reused thereafter. Construction is idempotent and
#: cheap to repeat, so no locking is required.
_NORMALIZER: StlbNormalizer | None = None

__all__ = ["stlb_match_and_replace", "suggest_canonical_text"]


def _get_normalizer() -> StlbNormalizer:
    """Build (once) and return the shared strict-gate STLB normalizer."""
    global _NORMALIZER
    if _NORMALIZER is None:
        from domains.construction.stlb.text_normalizer import StlbNormalizer

        _NORMALIZER = StlbNormalizer()
    return _NORMALIZER


def suggest_canonical_text(
    text: str,
    *,
    threshold: float = _SUGGEST_GATE,
) -> StlbSuggestion | None:
    """Return the strict STLB suggestion for ``text`` without touching it.

    Thin, non-destructive wrapper: the frozen ``StlbSuggestion`` contract is
    returned as-is when the matcher score clears ``threshold`` (default 0.85),
    else None. Never raises — an unavailable STLB fixture degrades to None.
    """
    if not text:
        return None
    try:
        return _get_normalizer().suggest_canonical(text, threshold=threshold)
    except Exception:  # noqa: BLE001 - fixtureless/offline envs degrade to None
        return None


def stlb_match_and_replace(text: str, *, threshold: float = _REPLACE_GATE) -> str:
    """Return ``text`` unchanged, or the STLB canonical description at gate.

    Explicit opt-in replacement: when a suggestion clears ``threshold``
    (default 0.90 — stricter than the 0.85 suggestion gate) and its canonical
    description differs from the input, the whitespace-collapsed canonical
    description is returned; otherwise the input is returned UNCHANGED.

    Never raises (fixture problems keep the input), and idempotent by
    construction: the canonical description matches its own position at
    ~1.0, so applying it again returns it unchanged.
    """
    if not text:
        return text
    try:
        suggestion = _get_normalizer().suggest_canonical(text, threshold=threshold)
    except Exception:  # noqa: BLE001 - fixtureless/offline envs keep the input
        return text
    if suggestion is None:
        return text
    canonical = " ".join(suggestion.description.split())
    return canonical if canonical and canonical != text else text
