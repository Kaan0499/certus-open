"""Standard-text normalizer (parser-integration layer, Wave 1).

SUGGESTION API — never silently rewrites caller text:

  suggest_canonical(text)  STRICT gate (0.85): returns the matched position's
                           DERIVED canonical description only when the matcher
                           score clears the gate, else None. The 0.85 gate
                           lives HERE (parser-integration layer); the matcher
                           itself defaults to the looser 0.6 because it returns
                           candidates for ranking/UI.
  normalize(text)          Light canonical normalization for matching purposes
                           (lowercase, collapse whitespace, strip trailing
                           punctuation). Does NOT fold umlauts and does NOT
                           replace text with reference wording.
"""

from __future__ import annotations

from domains.construction.stlb.matcher import StlbMatcher
from spec.contracts.pricing_reference import StlbSuggestion

#: Strict gate at the parser-integration layer (plan value): a suggestion only
#: replaces a position text after HUMAN confirmation, and only at this score.
STRICT_GATE = 0.85


class StlbNormalizer:
    """Strict suggestion gate + light text normalization."""

    def __init__(self, matcher: StlbMatcher | None = None) -> None:
        self._matcher = matcher or StlbMatcher()

    def suggest_canonical(
        self,
        text: str,
        *,
        threshold: float = STRICT_GATE,
    ) -> StlbSuggestion | None:
        """Canonical description of the matched reference position at score >= gate.

        Returns the position's derived canonical description (from the
        attribute grammar) — the CALLER text is never modified; this is a
        suggestion for the human-confirm flow. None below the gate.
        """
        best = self._matcher.best_score(text)
        if best is None or best[1] < threshold:
            return None
        definition, score = best
        return StlbSuggestion(
            stlb_code=definition.stlb_code,
            description=definition.canonical_description,
            unit=definition.unit_default or None,
            keywords=list(definition.keywords),
            match_score=round(score, 4),
        )

    @staticmethod
    def normalize(text: str) -> str:
        """Light normalization for matching: lowercase, collapse whitespace,
        strip trailing punctuation. Keeps umlauts; never reference wording."""
        collapsed = " ".join(text.split())
        return collapsed.rstrip(" .,;:!?").lower().strip()


__all__ = ["STRICT_GATE", "StlbNormalizer"]
