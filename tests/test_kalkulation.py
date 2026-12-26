"""Kalkulation tests (Wave 1, kalkulation): bottom-up rebuild.

The builder reconstructs the stated Einheitspreis bottom-up (rates +
Zuschlag, exact Decimal, rounded once at the end)
and the validator soft-checks a suggested price against it (OK | REVIEW,
never a hard KO; absence of a reference is NOT a flag). The 2019 example prices have
no BPI coverage (index starts 2020Q1) — the validator passes them through
un-valorized, so the expected deviations below are computed against the raw
reconstructions.
"""

from __future__ import annotations

from decimal import Decimal

from db.models.pricing_reference import KalkulationRule
from domains.construction.kalkulation import (
    KalkulationBuilder,
    KalkulationValidator,
    load_fixture,
    seed_reference_table,
)

_CENT = Decimal("0.02")


def _build(code: str):
    """Fixture-driven expected EP (placeholder/licensed swap needs no test edits)."""
    bundle = load_fixture()
    return next(b for b in bundle.builds if b.position_code == code)


# ---------------------------------------------------------------------------
# Builder: bottom-up reconstruction matches the stated Einheitspreis
# ---------------------------------------------------------------------------


def test_builder_kabelbruecke_reconstructs_stated_price() -> None:
    """'Kabelbrücke auslegen, befestigen' rebuilds to EX-K-01 at the stated EP."""
    build = _build("EX-K-01")
    result = KalkulationBuilder().build("Kabelbrücke auslegen, befestigen")
    assert result is not None
    assert result.position_code == "EX-K-01"
    assert abs(result.reconstructed_price - build.einheitspreis) <= _CENT


def test_builder_bauschild_reconstructs_stated_price() -> None:
    """'Bauschild aufstellen, ausrichten' rebuilds to EX-K-02 at the stated EP."""
    build = _build("EX-K-02")
    result = KalkulationBuilder().build("Bauschild aufstellen, ausrichten")
    assert result is not None
    assert result.position_code == "EX-K-02"
    assert abs(result.reconstructed_price - build.einheitspreis) <= _CENT


def test_builder_unknown_position_returns_none() -> None:
    """An unrelated position matches no build (no false match)."""
    assert KalkulationBuilder().build("Brandschutztür einbauen") is None


def test_fixture_bundle_ten_rules_and_builds_rebuild() -> None:
    """The bundle carries 10 rule rows (9 rates + ZUSCHLAG) and its builds
    each reconstruct their stated Einheitspreis (builder would raise else)."""
    bundle = load_fixture()
    assert len(bundle.rule_rows) == 10
    for build in bundle.builds:
        assert build.einheitspreis > 0


# ---------------------------------------------------------------------------
# Validator: OK on exact match, OK (no false alarm) without a reference
# ---------------------------------------------------------------------------


def test_validator_exact_suggestion_is_ok_with_zero_deviation() -> None:
    """The stated Einheitspreis deviates 0.0 from its own reconstruction."""
    build = _build("EX-K-01")
    validation = KalkulationValidator().validate(
        build.einheitspreis, "Kabelbrücke auslegen, befestigen"
    )
    assert validation.status == "OK"
    assert validation.deviation == 0.0
    assert validation.reconstructed_price == build.einheitspreis


def test_validator_unknown_position_is_ok_not_a_flag() -> None:
    """No reference = harmless OK pass with reconstructed_price None."""
    validation = KalkulationValidator().validate(Decimal("100.00"), "Brandschutztür einbauen")
    assert validation.status == "OK"
    assert validation.reconstructed_price is None
    assert validation.deviation is None
    assert "Keine Kalkulationsreferenz" in (validation.message or "")


def test_validator_low_suggestion_triggers_review() -> None:
    """5.00 EUR on the EX-K-02 reconstruction = a deep negative deviation.

    The 2019 price is not valorized (BPI coverage starts 2020Q1, factor 1.0),
    so the compared value IS the raw reconstruction: 5.00 is far below it,
    beyond the 0.20 threshold -> REVIEW.
    """
    build = _build("EX-K-02")
    validation = KalkulationValidator().validate(
        Decimal("5.00"), "Bauschild aufstellen, ausrichten"
    )
    assert validation.status == "REVIEW"
    assert validation.reconstructed_price == build.einheitspreis
    assert validation.deviation is not None
    assert abs(validation.deviation) > 0.20
    assert validation.deviation < 0  # the suggestion is BELOW the reconstruction
    assert "prüfen" in (validation.message or "")


# ---------------------------------------------------------------------------
# Seeder: idempotent upsert into kalkulation_rules (DB)
# ---------------------------------------------------------------------------


def test_seed_reference_table_is_idempotent(db_session) -> None:
    """A committed re-seed skips all 10 rules.

    The seeder's contract (seed.py) is "the caller commits — the seeder only
    adds rows to the session": idempotency is keyed on rows the seeder can
    SEE, and repo sessions run autoflush=False, so the second seed runs after
    the first one is committed (the other two Wave-1 seeders flush in-seed;
    this one deliberately does not).
    """
    assert seed_reference_table(db_session) == (10, 0)
    db_session.commit()
    assert seed_reference_table(db_session) == (0, 10)
    rows = db_session.query(KalkulationRule).all()
    assert len(rows) == 10
    assert {row.rule_type for row in rows} == {
        "LOHN_RATE",
        "EQUIP_RATE",
        "MATERIAL_RATE",
        "ZUSCHLAG",
    }
