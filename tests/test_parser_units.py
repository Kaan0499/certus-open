"""Wave 2a: DB-free tests for parser_onlv unit normalization + conversion.

Covers ``normalize_unit`` / ``convert_quantity`` (Error class "unit
mismatches"): conversion correctness across every dimension, dimension
mismatch -> None, unknown unit -> None, exact float results and the
never-raise contract. Pure string/float logic — no database, no fixtures.
"""

from __future__ import annotations

import pytest

from domains.construction.parser_onlv import (
    DIMENSIONS,
    UNIT_REGISTRY,
    convert_quantity,
    convertible,
    normalize_unit,
)
from domains.construction.parser_onlv.units import UNIT_ALIASES


class TestConversions:
    """Conversion correctness across all dimensions."""

    @pytest.mark.parametrize(
        ("qty", "src", "dst", "expected"),
        [
            # mass
            (1.0, "t", "kg", 1000.0),
            (2.5, "t", "kg", 2500.0),
            (500.0, "kg", "t", 0.5),
            (1.0, "to", "kg", 1000.0),
            (1.0, "to.", "kg", 1000.0),
            # length
            (1.0, "cm", "m", 0.01),
            (1.0, "mm", "m", 0.001),
            (100.0, "cm", "m", 1.0),
            (1.0, "m", "mm", 1000.0),
            (25.0, "lfm", "m", 25.0),
            # area
            (1.0, "qm", "m²", 1.0),
            (12.5, "m2", "m²", 12.5),
            (1.0, "QM", "m²", 1.0),
            # volume
            (1.0, "cbm", "m³", 1.0),
            (3.0, "m3", "m³", 3.0),
            # time
            (1.0, "Std.", "h", 1.0),
            (2.0, "Std", "h", 2.0),
            (2.0, "stunden", "h", 2.0),
            # identity + case-insensitivity
            (3.5, "m", "m", 3.5),
            (2.0, "kg", "KG", 2.0),
            (1.0, "T", "kg", 1000.0),
            # trailing-dot spellings
            (1.0, "t.", "kg.", 1000.0),
        ],
    )
    def test_conversion(self, qty: float, src: str, dst: str, expected: float) -> None:
        assert convert_quantity(qty, src, dst) == expected

    @pytest.mark.parametrize(
        ("qty", "src", "dst"),
        [(2.5, "t", "kg"), (25.0, "cm", "m"), (1.0, "mm", "m"), (5.0, "to", "kg")],
    )
    def test_roundtrip(self, qty: float, src: str, dst: str) -> None:
        there = convert_quantity(qty, src, dst)
        assert there is not None
        assert convert_quantity(there, dst, src) == pytest.approx(qty)


class TestDimensionMismatch:
    """Cross-dimension conversion returns None — never guesses."""

    @pytest.mark.parametrize(
        ("src", "dst"),
        [("t", "m"), ("m²", "m³"), ("h", "kg"), ("Stk", "m"), ("kg", "m²"), ("m", "h")],
    )
    def test_mismatch_returns_none(self, src: str, dst: str) -> None:
        assert convert_quantity(1.0, src, dst) is None
        assert convertible(src, dst) is False


class TestUnknownUnits:
    """Unknown spellings return None on either side of a conversion."""

    @pytest.mark.parametrize(
        ("src", "dst"),
        [
            ("xyz", "kg"),
            ("kg", "xyz"),
            ("", "kg"),
            ("kg", ""),
            ("   ", "kg"),
            ("monate", "h"),
            ("tag", "h"),  # deliberately absent: LV "Tag" is a working day
            ("min", "h"),  # deliberately absent: 1/60 breaks exact floats
        ],
    )
    def test_unknown_returns_none(self, src: str, dst: str) -> None:
        assert convert_quantity(1.0, src, dst) is None

    @pytest.mark.parametrize("unit", ["xyz", "", "   ", "tag", "min", "stunden.zeit"])
    def test_normalize_unknown_is_none(self, unit: str) -> None:
        assert normalize_unit(unit) is None


class TestNeverRaises:
    """The conversion contract: return None, never raise."""

    @pytest.mark.parametrize("qty", [float("nan"), float("inf"), float("-inf")])
    def test_nonfinite_quantities(self, qty: float) -> None:
        assert convert_quantity(qty, "t", "kg") is None

    def test_odd_unit_strings(self) -> None:
        for unit in ("!!!", "...", "\t", "m m", "25", "Std.."):
            assert convert_quantity(1.0, unit, "kg") is None
            assert convert_quantity(1.0, "kg", unit) is None


class TestNormalizeUnitAliases:
    """German LV unit spellings map onto the canonical ÖNORM-style unit."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("m", "m"),
            ("meter", "m"),
            ("lfm", "lm"),
            ("lfdm", "lm"),
            ("cm", "cm"),
            ("mm", "mm"),
            ("qm", "m²"),
            ("m2", "m²"),
            ("m²", "m²"),
            ("mb", "m²"),
            ("cbm", "m³"),
            ("m3", "m³"),
            ("m³", "m³"),
            ("fm", "m³"),
            ("kg", "kg"),
            ("t", "t"),
            ("to", "t"),
            ("to.", "t"),
            ("tonne", "t"),
            ("tonnen", "t"),
            ("Std.", "h"),
            ("std", "h"),
            ("Std", "h"),
            ("stunden", "h"),
            ("kilogramm", "kg"),
            ("kubikmeter", "m³"),
            ("laufmeter", "lm"),
            ("qm²", "m²"),
            ("stk", "Stk"),
            ("stück", "Stk"),
            ("stueck", "Stk"),
            ("pc", "Stk"),
            ("pcs", "Stk"),
            ("St", "Stk"),
            ("Psch", "pauschal"),
            ("psch", "pauschal"),
            ("pa", "pauschal"),
            ("ps", "pauschal"),
        ],
    )
    def test_alias(self, raw: str, expected: str) -> None:
        assert normalize_unit(raw) == expected

    def test_whitespace_insensitive(self) -> None:
        assert normalize_unit("  Std.  ") == "h"
        assert normalize_unit(" qm ") == "m²"

    def test_real_gaeb_spellings_covered(self) -> None:
        """Every unit spelling of the real eVergabe tender
        (``datasets/onlv_samples/public/gaeb/evergabe-3423066-Leistungsverzeichnis.X83``)
        is known to the registry — except the GAEB day unit "d" (the
        documented Tag exclusion: a working day has no SI hour factor)."""
        real_spellings = [
            "m",
            "m2",
            "m²",
            "m3",
            "m³",
            "t",
            "St",
            "Std",
            "Psch",
            "psch",
        ]
        for spelling in real_spellings:
            assert normalize_unit(spelling) is not None, spelling
        assert normalize_unit("d") is None

    def test_alias_spellings_unify_to_one_canonical(self) -> None:
        """The mixed m2/m² and m3/m³ spellings of one tender collapse onto
        one canonical each — the matcher-side basis for unit correctness."""
        assert {normalize_unit(u) for u in ("m2", "m²", "qm", "QM", "qm²")} == {"m²"}
        assert {normalize_unit(u) for u in ("m3", "m³", "cbm", "CBM")} == {"m³"}
        assert {normalize_unit(u) for u in ("Stk", "STK", "St", "stk", "pcs")} == {"Stk"}
        assert {normalize_unit(u) for u in ("PA", "Psch", "psch", "pauschal")} == {"pauschal"}
        assert {normalize_unit(u) for u in ("Std", "std", "Std.", "h")} == {"h"}


class TestRegistry:
    """The unit registry is internally consistent."""

    def test_required_canonical_units_present(self) -> None:
        assert {"m", "m²", "m³", "kg", "t", "h"} <= set(UNIT_REGISTRY)

    def test_factors_positive_and_dimensions_valid(self) -> None:
        for definition in UNIT_REGISTRY.values():
            assert definition.factor > 0
            assert definition.dimension in DIMENSIONS

    def test_every_alias_target_is_canonical(self) -> None:
        for target in set(UNIT_ALIASES.values()):
            assert target in UNIT_REGISTRY, f"alias target {target!r} not canonical"

    def test_base_units_have_factor_one(self) -> None:
        for base in ("m", "m²", "m³", "kg", "h"):
            assert UNIT_REGISTRY[base].factor == 1.0
            assert UNIT_REGISTRY[base].canonical == base
