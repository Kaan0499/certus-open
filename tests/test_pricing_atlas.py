"""Pricing-Atlas tests (Wave 1, pricing_atlas): loader, matcher, seeder.

The atlas is the GLOBAL market-side reference (invented example fixture):
load -> validate ranges, match -> region-gated AtlasMatch contract, seed ->
idempotent upserts into ``pricing_atlas`` + org vault projection via
``atlas_id`` (LOW-confidence reference estimates, never confirmed quotes).
"""

from __future__ import annotations

import uuid

from db.models.pricing_reference import PricingAtlas
from db.models.vault import VaultRecord
from domains.construction.pricing_atlas import (
    AtlasLoader,
    AtlasMatcher,
    AtlasSeeder,
    valorize_price,
    valorize_range,
)

ALLOWED_UNITS = {"St", "StWo", "m", "m2"}


def _entries() -> list:
    return AtlasLoader().load_fixture()


def _kabelbruecke_entry():
    """The fixture's Kabelbrücke row — expected values stay data-driven.

    Data-driven on purpose (placeholder/licensed swap must not touch tests).
    """
    return next(e for e in _entries() if e.atlas_code == "EX-020-01")


# ---------------------------------------------------------------------------
# Loader: fixture integrity (positive mids, ordered ranges, known units)
# ---------------------------------------------------------------------------


def test_load_fixture_thirteen_valid_entries() -> None:
    """The example fixture loads 13 entries with positive mids + sane ranges."""
    entries = _entries()
    assert len(entries) == 13
    for entry in entries:
        assert entry.price_mid is not None and entry.price_mid > 0, entry.atlas_code
        if entry.price_low is not None:
            assert entry.price_low <= entry.price_mid, entry.atlas_code
        if entry.price_high is not None:
            assert entry.price_mid <= entry.price_high, entry.atlas_code
        assert entry.unit in ALLOWED_UNITS, (entry.atlas_code, entry.unit)


# ---------------------------------------------------------------------------
# Matcher: Kabelbrücke hit, negative control, region gate
# ---------------------------------------------------------------------------


def test_matcher_kabelbruecke_hits_code_ex_020_01() -> None:
    """'Kabelbrücke auslegen' (unit m, DE) matches the EX-020-01 fixture row."""
    entry = _kabelbruecke_entry()
    matcher = AtlasMatcher(_entries())
    match = matcher.match("Kabelbrücke auslegen", unit="m", region="DE")
    assert match is not None
    assert match.atlas_code == "EX-020-01"
    assert match.match_score > 0.5
    assert match.price_range.low == entry.price_low
    assert match.price_range.mid == entry.price_mid
    assert match.price_range.high == entry.price_high


def test_matcher_exact_code_is_authoritative() -> None:
    """A query that IS an atlas code scores 1.0 on its row (region-gated)."""
    matcher = AtlasMatcher(_entries())
    match = matcher.match("EX-040-02", unit="m", region="DE")
    assert match is not None
    assert match.atlas_code == "EX-040-02"
    assert match.match_score == 1.0
    assert matcher.match("EX-040-02", region="AT") is None


def test_matcher_unrelated_position_returns_none() -> None:
    """A Baustromverteiler position matches NO atlas row (noise floor)."""
    matcher = AtlasMatcher(_entries())
    assert matcher.match("Baustromverteiler herstellen") is None


def test_matcher_region_gate_blocks_at_for_de_entries() -> None:
    """All fixture entries are DE — an AT query must never see them."""
    matcher = AtlasMatcher(_entries())
    assert matcher.match("Kabelbrücke auslegen", unit="m", region="AT") is None


# ---------------------------------------------------------------------------
# Valorization helpers: no-coverage prices pass through unchanged
# ---------------------------------------------------------------------------


def test_valorize_price_no_coverage_passthrough() -> None:
    """A 2019 price (BPI coverage starts 2020Q1) is returned unchanged."""
    entry = next(e for e in _entries() if e.atlas_code == "EX-020-01")
    assert valorize_price(entry) == entry.price_mid


def test_valorize_range_bounds_follow_the_mid() -> None:
    """valorize_range returns (low, mid, high) with low <= mid <= high."""
    entry = _kabelbruecke_entry()
    low, mid, high = valorize_range(entry)
    assert low == entry.price_low
    assert mid == entry.price_mid
    assert high == entry.price_high


# ---------------------------------------------------------------------------
# Seeder: idempotent reference-table upsert + org vault projection (DB)
# ---------------------------------------------------------------------------


def test_seed_reference_table_is_idempotent(db_session) -> None:
    """First seed inserts all 13 rows, a second seed skips them all."""
    seeder = AtlasSeeder()
    assert seeder.seed_reference_table(db_session) == (13, 0)
    assert seeder.seed_reference_table(db_session) == (0, 13)
    assert db_session.query(PricingAtlas).count() == 13


def test_seed_vault_from_atlas_projects_and_is_idempotent(db_session, bootstrap_org) -> None:
    """The org vault projection seeds once via atlas_id, skips on rerun."""
    org_id = uuid.UUID(bootstrap_org)
    seeder = AtlasSeeder()
    seeded, skipped = seeder.seed_vault_from_atlas(db_session, org_id)
    assert seeded == 13
    assert skipped == 0
    assert seeder.seed_vault_from_atlas(db_session, org_id) == (0, seeded)

    atlas_row = db_session.query(PricingAtlas).filter(PricingAtlas.atlas_code == "EX-020-01").one()
    record = (
        db_session.query(VaultRecord)
        .filter(VaultRecord.org_id == org_id, VaultRecord.atlas_id == atlas_row.id)
        .one()
    )
    assert record.position_text == "Kabelbrücke überfahrbar auslegen"
    entry = _kabelbruecke_entry()
    assert record.price_raw == entry.price_mid
    # No BPI coverage for 2019: the valorized price equals the raw mid.
    assert record.price_valorized == record.price_raw
    assert record.atlas_id is not None
    assert record.component_breakdown == {
        "labor": float(entry.labor),
        "material": float(entry.material),
        "equipment": None,
    }
    assert record.provenance["source"] == "EXAMPLE"
    assert record.provenance["atlas_seed"] is True
    assert "atlas-seeded" in record.quality and "confidence:low" in record.quality
