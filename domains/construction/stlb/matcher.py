"""Standard-text position matcher (Wave 1): free LV text -> best reference position + score.

Scoring design (Wave 1):

  score = min(1.0, W_KEYWORD_COVERAGE * coverage
                   + W_TOKEN_OVERLAP * containment
                   + grammar_bonus)

  coverage    fraction of the position's keywords appearing (substring, on
              umlaut-folded normalized text — inflection tolerant, so
              "Innenwand" matches "Innenwandflächen").
  containment directional token overlap |text ∩ surface| / |text| over the
              position's FULL lexical surface (short + keywords + derived
              description + every attribute value): how much of the caller's
              wording is this position's grammar vocabulary. Directional
              (not symmetric Jaccard) on purpose — the surface enumerates the
              whole grammar, so symmetric Jaccard would punish positions for
              grammar size and mathematically cap branch-mentioning texts
              below the parser layer's strict gate.
  bonus       +0.1 per attribute DIMENSION with a value string found in the
              text (word-boundary anchored, capped at +0.3) — the second pass
              that captures the attribute grammar itself.

Thresholds: the MATCHER defaults to 0.6 because it returns CANDIDATES; the
strict 0.85 gate is applied at the parser-integration layer
(StlbNormalizer.suggest_canonical), which sees the same scores.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from domains.construction.stlb.loader import StlbTextDef, load_fixture
from spec.contracts.pricing_reference import StlbSuggestion

#: Blend weights (calibratable constants, mirror of pricing_agent/retrieval.py).
W_KEYWORD_COVERAGE = 0.6
W_TOKEN_OVERLAP = 0.4

#: Grammar bonus: +0.1 per dimension hit, capped at +0.3.
BONUS_PER_DIMENSION = 0.1
BONUS_CAP = 0.3

#: Matcher default: candidates, not the strict parser-integration gate.
MATCHER_THRESHOLD = 0.6

#: Minimum normalized length of an attribute value considered for the bonus
#: (skips degenerate short header values).
_MIN_VALUE_LEN = 4

_FOLD = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "ß": "ss"})
_TOKEN_RE = re.compile(r"[a-z0-9]+")


def normalize_german(text: str) -> str:
    """Lowercase, umlaut-fold, strip punctuation, collapse whitespace."""
    lowered = text.lower().translate(_FOLD)
    return " ".join(_TOKEN_RE.findall(lowered))


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower().translate(_FOLD)))


def _contains_word(haystack: str, needle: str) -> bool:
    """Boundary-anchored substring check (no partial-word artifacts)."""
    return re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", haystack) is not None


@dataclass(frozen=True)
class _Prepared:
    """Pre-normalized per-position match data (built once per matcher)."""

    definition: StlbTextDef
    normalized_keywords: tuple[str, ...]
    surface: frozenset[str]
    dimension_values: tuple[tuple[str, tuple[str, ...]], ...]


class StlbMatcher:
    """Scores a free position text against the reference positions."""

    def __init__(self, positions: list[StlbTextDef] | None = None) -> None:
        defs = positions if positions is not None else load_fixture()
        self._prepared: list[_Prepared] = [self._prepare(d) for d in defs]

    @staticmethod
    def _prepare(definition: StlbTextDef) -> _Prepared:
        normalized_keywords = tuple(normalize_german(k) for k in definition.keywords)
        surface_texts = [definition.short, definition.canonical_description]
        surface_texts.extend(definition.keywords)
        surface_texts.extend(v for vals in definition.attributes.values() for v in vals)
        surface = frozenset().union(*(_tokens(t) for t in surface_texts if t))
        dimension_values = tuple(
            (
                dim,
                tuple(
                    v for v in (normalize_german(val) for val in vals) if len(v) >= _MIN_VALUE_LEN
                ),
            )
            for dim, vals in definition.attributes.items()
        )
        return _Prepared(
            definition=definition,
            normalized_keywords=normalized_keywords,
            surface=surface,
            dimension_values=dimension_values,
        )

    def score(self, text: str, definition: _Prepared) -> float:
        """Combined score of ``text`` against one prepared position (0..1)."""
        normalized = normalize_german(text)
        if not normalized:
            return 0.0
        keyword_hits = sum(1 for kw in definition.normalized_keywords if kw and kw in normalized)
        coverage = keyword_hits / len(definition.normalized_keywords)
        text_tokens = _tokens(text)
        if text_tokens:
            containment = len(text_tokens & definition.surface) / len(text_tokens)
        else:
            containment = 0.0
        bonus = 0.0
        for _dim, values in definition.dimension_values:
            if any(_contains_word(normalized, value) for value in values):
                bonus += BONUS_PER_DIMENSION
        bonus = min(bonus, BONUS_CAP)
        return min(
            1.0,
            W_KEYWORD_COVERAGE * coverage + W_TOKEN_OVERLAP * containment + bonus,
        )

    def best_score(self, text: str) -> tuple[StlbTextDef, float] | None:
        """(definition, score) of the best position, WITHOUT threshold — None
        only when the matcher has no positions. Calibration/testing entry."""
        if not self._prepared:
            return None
        best_def, best_score = self._prepared[0], self.score(text, self._prepared[0])
        for prepared in self._prepared[1:]:
            current = self.score(text, prepared)
            if current > best_score:
                best_def, best_score = prepared, current
        return best_def.definition, best_score

    def match(self, text: str, *, threshold: float = MATCHER_THRESHOLD) -> StlbSuggestion | None:
        """Best position at/above ``threshold`` as a frozen-contract suggestion."""
        best = self.best_score(text)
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


__all__ = [
    "BONUS_CAP",
    "BONUS_PER_DIMENSION",
    "MATCHER_THRESHOLD",
    "W_KEYWORD_COVERAGE",
    "W_TOKEN_OVERLAP",
    "StlbMatcher",
    "normalize_german",
]
