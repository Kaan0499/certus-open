"""Wave 2a: DB-free tests for parser_onlv synonym normalization.

Covers ``normalize_position_text`` (Error class "wording variants"):
canonicalization across real-world-ish German LV wording variants,
idempotence, number protection (German comma decimals, strength grades) and
robustness on empty/odd input. Pure string logic — no database, no fixtures.
"""

from __future__ import annotations

import re

import pytest

from domains.construction.parser_onlv import SYNONYM_TABLE, normalize_position_text

#: Real-world-ish German LV short-text variants -> expected canonical form.
#: Numbers, units and unknown words pass through untouched.
CANONICALIZATION_CASES: list[tuple[str, str]] = [
    ("Betonwand", "betonwand"),
    ("Wand aus Beton", "betonwand"),
    ("WAND AUS BETON", "betonwand"),
    ("Malerarbeiten", "malerarbeiten"),
    ("Anstricharbeiten", "malerarbeiten"),
    ("Anstrich- und Malerarbeiten", "malerarbeiten"),
    # Two-pass case: "u." -> "und" first, then the phrase collapses.
    ("Anstrich u. Malerarbeiten", "malerarbeiten"),
    ("Rückbau", "abbruch"),
    ("Entsorgung inkl. Containerstellung", "entsorgung inklusive containerstellung"),
    ("Aushub u. Abfuhr", "bodenaushub und entsorgung"),
    ("bzw. mind. 3 Std.", "beziehungsweise mindestens 3 std"),
    ("ca. 25 m³ Beton", "circa 25 m³ beton"),
    ("Fassadengerüst", "gerüst"),
    ("Absetzcontainer stellen", "container stellen"),
    ("Transportbeton C30/37", "beton c30/37"),
]


class TestCanonicalization:
    """Curated German wording variants collapse to one canonical form."""

    @pytest.mark.parametrize(("raw", "expected"), CANONICALIZATION_CASES)
    def test_variant_maps_to_canonical(self, raw: str, expected: str) -> None:
        assert normalize_position_text(raw) == expected

    def test_whitespace_and_case_normalized(self) -> None:
        assert normalize_position_text("  BETONWAND   ") == "betonwand"
        assert normalize_position_text("Wand   aus\tBeton\n") == "betonwand"

    def test_abbreviation_expansion(self) -> None:
        assert normalize_position_text("inkl. MwSt") == "inklusive mwst"
        assert normalize_position_text("Stahl u. Beton") == "stahl und beton"

    def test_word_boundary_never_rewrites_inside_compound(self) -> None:
        # "container" must not fire inside "Containerstellung", "erde" not
        # inside "Erdarbeiten".
        assert normalize_position_text("Containerstellung") == "containerstellung"
        assert normalize_position_text("Erdarbeiten") == "erdarbeiten"


class TestIdempotence:
    """normalize(normalize(x)) == normalize(x) for every input class."""

    @pytest.mark.parametrize(("raw", "expected"), CANONICALIZATION_CASES)
    def test_canonicalization_cases(self, raw: str, expected: str) -> None:
        once = normalize_position_text(raw)
        assert once == expected
        assert normalize_position_text(once) == once

    @pytest.mark.parametrize("term", sorted(SYNONYM_TABLE))
    def test_canonical_terms_are_fixpoints(self, term: str) -> None:
        assert normalize_position_text(term) == term

    @pytest.mark.parametrize(
        "odd", ["", "   ", "!!!", "---", "\t\n", "... 25 ...", "???", "m³ 25,5"]
    )
    def test_odd_inputs_idempotent(self, odd: str) -> None:
        once = normalize_position_text(odd)
        assert normalize_position_text(once) == once


class TestNumbersNeverTouched:
    """German comma decimals, thousands dots and strength grades survive."""

    def test_concrete_grade_and_quantity_kept(self) -> None:
        assert normalize_position_text("Beton C30/37 25 m³") == "beton c30/37 25 m³"

    def test_german_comma_decimal_kept(self) -> None:
        assert normalize_position_text("25,5 m³ Beton") == "25,5 m³ beton"
        assert normalize_position_text("1.000 Stk Winkel") == "1.000 stk winkel"

    @pytest.mark.parametrize(
        "raw",
        [
            "Beton C30/37 25 m³",
            "Menge 25,5 bzw. 30",
            "1.000 Stk u. 2.500,75 kg",
            "3/4 Zoll Rohr ca. 12 m",
            "Wand aus Beton 30/37 100,5 m²",
        ],
    )
    def test_digit_multiset_unchanged(self, raw: str) -> None:
        result = normalize_position_text(raw)
        assert re.findall(r"\d+", result) == re.findall(r"\d+", raw)
        for number in re.findall(r"\d+(?:[.,]\d+)*(?:/\d+)*", raw):
            assert number in result


class TestTableSanity:
    """The curated table stays acyclic, unique and lowercase-punctuation-free."""

    def test_no_duplicate_variants(self) -> None:
        seen: set[str] = set()
        for variants in SYNONYM_TABLE.values():
            for variant in variants:
                assert variant not in seen, f"duplicate variant {variant!r}"
                seen.add(variant)

    def test_acyclic_canonical_never_a_variant(self) -> None:
        all_variants = {v for variants in SYNONYM_TABLE.values() for v in variants}
        for canonical in SYNONYM_TABLE:
            assert canonical not in all_variants, f"{canonical!r} appears as a variant"

    def test_variants_lowercase_and_punctuation_free(self) -> None:
        for canonical, variants in SYNONYM_TABLE.items():
            for term in (canonical, *variants):
                assert term == term.lower()
                assert term == " ".join(term.split())
                assert not re.search(r"[.,;:!?()\[\]/-]", term)
