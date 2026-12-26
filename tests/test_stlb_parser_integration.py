"""Parser-integration layer tests: standard-text suggestions (plan §5.1).

Covers ``domains/construction/parser_onlv/stlb_canonical.py`` — the
NON-DESTRUCTIVE bridge between ONLV text normalization and the reference
grammar (``domains/construction/stlb``, invented example fixture):

* ``stlb_match_and_replace`` — opt-in replacement at the STRICT 0.90 gate;
  input unchanged below the gate / for unknown text / on garbage; idempotent.
* ``suggest_canonical_text`` — thin suggestion wrapper (0.85 gate), returns
  the frozen contract as-is, never rewrites.
* ``normalize_position_text(apply_stlb=True)`` — opt-in kwarg; default False
  is byte-identical to the legacy behavior; idempotent with the flag on.
* The curated masonry synonym groups and the untouched legacy groups.

Pure string logic — no database, no fixtures.
"""

from __future__ import annotations

import pytest

from domains.construction.parser_onlv import (
    SYNONYM_TABLE,
    normalize_position_text,
    stlb_match_and_replace,
    suggest_canonical_text,
)
from spec.contracts.pricing_reference import StlbSuggestion

#: Known strong match (same string as tests/test_stlb.py): scores 1.0 onto
#: EX-W-01 — clears the 0.90 replacement gate AND the 0.85 suggestion gate.
FULL_GRAMMAR_TEXT = "Leitungsschlitz in Innenwand mit Nutfräse für Elektrokabel, später verputzen"

#: Mid-band text: ~0.86 — above the 0.85 suggestion gate, below the 0.90
#: replace gate. Documents that the two gates are intentionally distinct.
MID_BAND_TEXT = "Leitungsschlitz in Innenwand mit Nutfräse"

#: The derived canonical description starts with the position title and
#: the first grammar values (ort/werkzeug) — sanity prefix for assertions.
CANONICAL_PREFIX = "Leitungsschlitz in Innenwand, mit Nutfräse"

#: Expected output of the legacy (apply_stlb=False) normalization: lowercase,
#: punctuation-free, synonyms NOT hit, numbers verbatim — i.e. NO reference wording.
PLAIN_NORMALIZED = "leitungsschlitz in innenwand mit nutfräse für elektrokabel später verputzen"


# ---------------------------------------------------------------------------
# stlb_match_and_replace: opt-in replacement at the strict 0.90 gate
# ---------------------------------------------------------------------------


class TestMatchAndReplace:
    """Replacement only on a near-exact reference match; input otherwise."""

    def test_strong_match_returns_canonical(self) -> None:
        result = stlb_match_and_replace(FULL_GRAMMAR_TEXT)
        assert result != FULL_GRAMMAR_TEXT
        assert result == " ".join(result.split())  # whitespace-collapsed
        suggestion = suggest_canonical_text(FULL_GRAMMAR_TEXT)
        assert suggestion is not None
        assert result == " ".join(suggestion.description.split())

    def test_strong_match_canonical_starts_with_stlb_title(self) -> None:
        result = stlb_match_and_replace(FULL_GRAMMAR_TEXT)
        assert result.startswith(CANONICAL_PREFIX)

    def test_replace_is_idempotent(self) -> None:
        once = stlb_match_and_replace(FULL_GRAMMAR_TEXT)
        assert stlb_match_and_replace(once) == once

    def test_mid_band_below_replace_gate_unchanged(self) -> None:
        suggestion = suggest_canonical_text(MID_BAND_TEXT)
        assert suggestion is not None
        assert 0.85 <= suggestion.match_score < 0.90
        assert stlb_match_and_replace(MID_BAND_TEXT) == MID_BAND_TEXT

    def test_mid_band_replaces_at_explicit_085_threshold(self) -> None:
        result = stlb_match_and_replace(MID_BAND_TEXT, threshold=0.85)
        assert result.startswith(CANONICAL_PREFIX)

    def test_unknown_text_unchanged(self) -> None:
        assert stlb_match_and_replace("Kabelbrücke auslegen") == "Kabelbrücke auslegen"

    def test_single_keyword_below_gate_unchanged(self) -> None:
        assert stlb_match_and_replace("Leitungsschlitz") == "Leitungsschlitz"

    @pytest.mark.parametrize("garbage", ["", "   ", "!!!", "???", "--- 25,5 ---"])
    def test_garbage_never_raises_and_keeps_input(self, garbage: str) -> None:
        assert stlb_match_and_replace(garbage) == garbage

    def test_none_input_never_raises(self) -> None:
        # Defensive degrade: input unchanged (no rewrite, no exception).
        assert stlb_match_and_replace(None) is None  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# suggest_canonical_text: non-destructive suggestion wrapper (0.85 gate)
# ---------------------------------------------------------------------------


class TestSuggestCanonicalText:
    """The wrapper returns the frozen contract as-is; nothing is rewritten."""

    def test_strong_match_returns_contract_as_is(self) -> None:
        suggestion = suggest_canonical_text(FULL_GRAMMAR_TEXT)
        assert isinstance(suggestion, StlbSuggestion)
        assert suggestion.stlb_code == "EX-W-01"
        assert suggestion.description
        assert suggestion.match_score >= 0.85
        assert suggestion.keywords

    def test_is_deterministic(self) -> None:
        first = suggest_canonical_text(FULL_GRAMMAR_TEXT)
        second = suggest_canonical_text(FULL_GRAMMAR_TEXT)
        assert first == second

    def test_below_gate_returns_none(self) -> None:
        assert suggest_canonical_text("Mobiltoilette aufstellen") is None
        assert suggest_canonical_text("") is None

    def test_suggestion_is_advisory_only(self) -> None:
        # The suggestion text is RETURNED, the caller's text is a separate
        # immutable string that flows out of this call unchanged.
        original = FULL_GRAMMAR_TEXT
        suggestion = suggest_canonical_text(original)
        assert suggestion is not None
        assert original == FULL_GRAMMAR_TEXT
        assert suggestion.description != original


# ---------------------------------------------------------------------------
# normalize_position_text: opt-in apply_stlb kwarg (default False)
# ---------------------------------------------------------------------------


class TestNormalizeApplyStlb:
    """apply_stlb=True chains the standard-text layer at the very end; default off."""

    def test_default_output_has_no_stlb_wording(self) -> None:
        assert normalize_position_text(FULL_GRAMMAR_TEXT) == PLAIN_NORMALIZED

    def test_apply_stlb_replaces_high_confidence_text(self) -> None:
        out = normalize_position_text(FULL_GRAMMAR_TEXT, apply_stlb=True)
        assert out.startswith(CANONICAL_PREFIX)
        assert out != PLAIN_NORMALIZED
        assert out == " ".join(out.split())

    def test_apply_stlb_is_idempotent(self) -> None:
        once = normalize_position_text(FULL_GRAMMAR_TEXT, apply_stlb=True)
        twice = normalize_position_text(once, apply_stlb=True)
        assert twice == once

    def test_apply_stlb_low_score_passes_through(self) -> None:
        raw = "Kabelbrücke auslegen"
        assert normalize_position_text(raw, apply_stlb=True) == "kabelbrücke auslegen"

    def test_default_and_flagged_agree_below_gate(self) -> None:
        raw = "Aushub u. Abfuhr"
        assert normalize_position_text(raw) == "bodenaushub und entsorgung"
        assert normalize_position_text(raw, apply_stlb=True) == (normalize_position_text(raw))


# ---------------------------------------------------------------------------
# Curated synonym groups: masonry additions, legacy groups untouched
# ---------------------------------------------------------------------------


class TestSynonymGroups:
    """New masonry groups collapse; legacy groups are untouched."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("Schlitze herstellen", "schlitzen herstellen"),
            ("Schlitzarbeiten u. Mauer", "schlitzen und mauerwerk"),
            ("Ziegelmauerwerk 25 cm", "mauerwerk 25 cm"),
            ("Anschluss verzahnen", "anschluss verzahnung"),
            ("Mauerziegel", "mauerziegel"),  # compound never rewritten
        ],
    )
    def test_masonry_groups(self, raw: str, expected: str) -> None:
        assert normalize_position_text(raw) == expected

    @pytest.mark.parametrize("term", ["mauerwerk", "schlitzen", "verzahnung"])
    def test_new_canonical_terms_are_fixpoints(self, term: str) -> None:
        assert normalize_position_text(term) == term

    def test_legacy_group_values_unchanged(self) -> None:
        assert SYNONYM_TABLE["betonwand"] == ("wand aus beton", "wand in beton")
        assert SYNONYM_TABLE["malerarbeiten"] == (
            "anstricharbeiten",
            "anstrich und malerarbeiten",
        )
        assert SYNONYM_TABLE["bodenaushub"] == ("aushub", "erde")
        assert SYNONYM_TABLE["abbruch"] == ("rückbau", "demontage")

    def test_legacy_normalization_unchanged(self) -> None:
        assert normalize_position_text("betonwand") == "betonwand"
        assert normalize_position_text("Anstrich u. Malerarbeiten") == "malerarbeiten"
        assert normalize_position_text("Beton C30/37 25 m³") == "beton c30/37 25 m³"
        assert normalize_position_text("25,5 m³ Beton") == "25,5 m³ beton"
        assert normalize_position_text("Containerstellung") == "containerstellung"
        assert normalize_position_text("Erdarbeiten") == "erdarbeiten"

    def test_new_groups_are_expert_defensible(self) -> None:
        # Acyclic by construction: canonical terms never appear as variants.
        all_variants = {v for variants in SYNONYM_TABLE.values() for v in variants}
        for canonical in ("mauerwerk", "schlitzen", "verzahnung"):
            assert canonical in SYNONYM_TABLE
            assert canonical not in all_variants
