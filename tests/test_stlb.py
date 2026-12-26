"""Standard-text tests (Wave 1, stlb): loader, matcher, strict normalizer, seeder.

The packaged fixture is invented example data: 3 wall-chase positions, each
with its own attribute grammar, matched with keyword-coverage +
token-overlap + grammar bonus. The matcher returns CANDIDATES (>= 0.6);
the parser-integration layer (StlbNormalizer) applies the STRICT 0.85 gate.
"""

from __future__ import annotations

from db.models.pricing_reference import StlbText
from domains.construction.stlb import (
    StlbLoader,
    StlbMatcher,
    StlbNormalizer,
    seed_reference_table,
)

FULL_GRAMMAR_TEXT = "Leitungsschlitz in Innenwand mit Nutfräse für Elektrokabel, später verputzen"


# ---------------------------------------------------------------------------
# Loader: 3 example positions, unique codes, keywords present
# ---------------------------------------------------------------------------


def test_load_fixture_three_positions_with_codes_and_keywords() -> None:
    """The example fixture loads exactly EX-W-01..03, each with keywords."""
    defs = StlbLoader.load_fixture()
    assert [d.stlb_code for d in defs] == ["EX-W-01", "EX-W-02", "EX-W-03"]
    for definition in defs:
        assert definition.short, definition.stlb_code
        assert len(definition.keywords) > 0, definition.stlb_code


# ---------------------------------------------------------------------------
# Matcher: candidate-level (threshold 0.6)
# ---------------------------------------------------------------------------


def test_matcher_full_grammar_text_hits_ex_w_01() -> None:
    """A full-grammar Leitungsschlitz text scores > 0.7 onto EX-W-01."""
    suggestion = StlbMatcher().match(FULL_GRAMMAR_TEXT)
    assert suggestion is not None
    assert suggestion.stlb_code == "EX-W-01"
    assert suggestion.match_score > 0.7


def test_matcher_unrelated_text_below_threshold_returns_none() -> None:
    """'Kabelbrücke auslegen' shares no grammar vocabulary -> None."""
    assert StlbMatcher().match("Kabelbrücke auslegen") is None


# ---------------------------------------------------------------------------
# StlbNormalizer: STRICT 0.85 suggestion gate
# ---------------------------------------------------------------------------


def test_suggest_canonical_accepts_full_grammar_text() -> None:
    """The Leitungsschlitz text clears the strict gate (>= 0.85) onto EX-W-01."""
    suggestion = StlbNormalizer().suggest_canonical(FULL_GRAMMAR_TEXT)
    assert suggestion is not None
    assert suggestion.stlb_code == "EX-W-01"
    assert suggestion.match_score >= 0.85
    assert suggestion.description.startswith("Leitungsschlitz")


def test_suggest_canonical_rejects_unrelated_text() -> None:
    """'Mobiltoilette aufstellen' is far below the strict gate -> None (no rewrite)."""
    assert StlbNormalizer().suggest_canonical("Mobiltoilette aufstellen") is None


# ---------------------------------------------------------------------------
# Seeder: idempotent upsert into stlb_texts (DB)
# ---------------------------------------------------------------------------


def test_seed_reference_table_is_idempotent(db_session) -> None:
    """First seed inserts all 3 rows, a second seed skips them all."""
    assert seed_reference_table(db_session) == (3, 0)
    assert seed_reference_table(db_session) == (0, 3)
    rows = db_session.query(StlbText).all()
    assert len(rows) == 3
    assert {row.stlb_code for row in rows} == {"EX-W-01", "EX-W-02", "EX-W-03"}
