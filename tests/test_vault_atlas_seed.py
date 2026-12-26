"""Vault atlas seeding (plan §5.4/§7.4): repository + POST /api/v1/vault/seed-from-atlas.

The packaged example fixture (13 DE entries) is projected into an
org's vault as LOW-confidence reference estimates: price_raw = atlas mid, the
fixture range + component split, an atlas_id FK to the global pricing_atlas
row and provenance "atlas:EXAMPLE" (no source document — reference
estimates, never confirmed quotes). Idempotent per org via the ingestion
normalized-text key; a broken entry lands in the report's error list
(report-not-fail, never a 500); unknown atlas sources/regions are 422 at the
API. DB: real Postgres (CERTUS_TEST_DATABASE_URL, conftest migrations) with
truncate isolation — the global pricing_atlas seeder runs ONLY against the
test database here.
"""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import date

import pytest

from db.models.pricing_reference import PricingAtlas
from db.models.vault import VaultRecord
from domains.construction.pricing_atlas.loader import AtlasLoader
from domains.construction.vault.repository import (
    ATLAS_SOURCE_EXAMPLE,
    SeedReport,
    VaultRepository,
)

JWT = "vault-atlas-seed-0123456789abcdef"  # >= 32 chars, enables the auth gate
KABELBRUECKE_CODE = "EX-020-01"
FIXTURE_TRADE = "BAUSTELLENEINRICHTUNG"
EMAIL = "max.mustermann@musterbau.example.com"
NAME = "Max Mustermann"
PASSWORD = "Atlas-Seed-2026!"

ENDPOINT = "/api/v1/vault/seed-from-atlas"


def _seed_body(**overrides: object) -> dict:
    body: dict = {"atlas_source": ATLAS_SOURCE_EXAMPLE}
    body.update(overrides)
    return body


def _authed_client(make_app, email: str = EMAIL, name: str = NAME):
    """A TestClient with a registered (session-cookie authenticated) user."""
    client = make_app(jwt_secret=JWT)
    resp = client.post(
        "/api/v1/auth/register",
        json={"name": name, "email": email, "password": PASSWORD},
    )
    assert resp.status_code == 201, resp.text
    return client


class TestSeedFromAtlasRepository:
    """Direct repository tests (owner session bypasses RLS, like the D4 tests)."""

    def test_seeds_thirteen_records_with_full_atlas_linkage(self, db_session, bootstrap_org):
        """One run seeds all 13 fixture entries, linked to the global atlas."""
        report = VaultRepository(db_session, bootstrap_org).seed_from_atlas(
            atlas_source=ATLAS_SOURCE_EXAMPLE
        )
        assert isinstance(report, SeedReport)
        assert report.seeded == 13
        assert report.skipped_existing == 0
        assert report.errors == []
        org_id = uuid.UUID(bootstrap_org)
        records = db_session.query(VaultRecord).filter(VaultRecord.org_id == org_id).all()
        assert len(records) == 13

        kabelbruecke = next(
            r for r in records if r.position_text == "Kabelbrücke überfahrbar auslegen"
        )
        atlas_row = (
            db_session.query(PricingAtlas)
            .filter(PricingAtlas.atlas_code == KABELBRUECKE_CODE, PricingAtlas.region == "DE")
            .one()
        )
        assert kabelbruecke.atlas_id == atlas_row.id
        assert kabelbruecke.unit == "m"
        # Data-driven expectations: the vault projection mirrors the fixture row.
        entry = next(e for e in AtlasLoader().load_fixture() if e.atlas_code == KABELBRUECKE_CODE)
        assert kabelbruecke.price_raw == entry.price_mid
        assert kabelbruecke.price_range_low == entry.price_low
        assert kabelbruecke.price_range_high == entry.price_high
        assert kabelbruecke.component_breakdown == {
            "labor": float(entry.labor),
            "material": float(entry.material),
            "equipment": None,
        }
        assert kabelbruecke.provenance["source"] == "atlas:EXAMPLE"
        assert kabelbruecke.provenance["doc"] is None
        assert kabelbruecke.provenance["atlas_code"] == KABELBRUECKE_CODE
        assert kabelbruecke.date == date(2019, 1, 1)
        assert "atlas-seeded" in (kabelbruecke.quality or [])
        assert "confidence:low" in (kabelbruecke.quality or [])

    def test_second_run_skips_all_existing(self, db_session, bootstrap_org):
        """Idempotency: the rerun seeds nothing and reports 13 skips."""
        repo = VaultRepository(db_session, bootstrap_org)
        assert repo.seed_from_atlas(atlas_source=ATLAS_SOURCE_EXAMPLE).seeded == 13
        second = repo.seed_from_atlas(atlas_source=ATLAS_SOURCE_EXAMPLE)
        assert second.seeded == 0
        assert second.skipped_existing == 13
        assert second.errors == []
        assert db_session.query(VaultRecord).count() == 13

    def test_region_filter_de_present_at_empty(self, db_session, bootstrap_org):
        """All fixture entries are DE: AT seeds nothing (case-insensitive 'de' does)."""
        repo = VaultRepository(db_session, bootstrap_org)
        at = repo.seed_from_atlas(region="AT")
        assert at.seeded == 0
        assert at.skipped_existing == 0
        assert at.errors == []
        assert db_session.query(VaultRecord).count() == 0
        de = repo.seed_from_atlas(region="de")
        assert de.seeded == 13

    def test_trade_filter(self, db_session, bootstrap_org):
        """An unknown trade matches no entry; the fixture trade matches all 13."""
        repo = VaultRepository(db_session, bootstrap_org)
        no_match = repo.seed_from_atlas(trade="MALERARBEITEN")
        assert no_match.seeded == 0
        assert no_match.skipped_existing == 0
        assert no_match.errors == []
        assert db_session.query(VaultRecord).count() == 0
        matching = repo.seed_from_atlas(trade=FIXTURE_TRADE)
        assert matching.seeded == 13

    def test_unknown_atlas_source_raises_value_error(self, db_session, bootstrap_org):
        """Only the packaged EXAMPLE source is supported (API maps to 422)."""
        with pytest.raises(ValueError, match="unsupported atlas source"):
            VaultRepository(db_session, bootstrap_org).seed_from_atlas(atlas_source="BKI_2024")
        assert db_session.query(VaultRecord).count() == 0
        assert db_session.query(PricingAtlas).count() == 0

    def test_broken_entry_is_reported_not_raised(self, db_session, bootstrap_org, monkeypatch):
        """One failing entry lands in errors; the other 12 still seed (no 500)."""
        entries = list(AtlasLoader().load_fixture())
        broken = replace(entries[0], price_mid=None)
        entries[0] = broken
        monkeypatch.setattr(AtlasLoader, "load_fixture", lambda self, path=None: entries)
        report = VaultRepository(db_session, bootstrap_org).seed_from_atlas(
            atlas_source=ATLAS_SOURCE_EXAMPLE
        )
        assert report.seeded == 12
        assert len(report.errors) == 1
        assert broken.atlas_code in report.errors[0]
        org_id = uuid.UUID(bootstrap_org)
        assert db_session.query(VaultRecord).filter(VaultRecord.org_id == org_id).count() == 12


class TestSeedFromAtlasEndpoint:
    """POST /api/v1/vault/seed-from-atlas over the real DB-backed app."""

    def test_seeds_and_is_idempotent(self, make_app):
        client = _authed_client(make_app)
        res = client.post(ENDPOINT, json=_seed_body())
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["seeded"] == 13
        assert body["skipped_existing"] == 0
        assert body["errors"] == []
        rerun = client.post(ENDPOINT, json=_seed_body())
        assert rerun.status_code == 200
        assert rerun.json()["seeded"] == 0
        assert rerun.json()["skipped_existing"] == 13

    def test_unknown_atlas_source_is_422(self, make_app):
        client = _authed_client(make_app)
        res = client.post(ENDPOINT, json=_seed_body(atlas_source="BKI_2024"))
        assert res.status_code == 422
        assert "Unbekannte Atlas-Quelle" in res.json()["detail"]

    def test_bad_region_is_422(self, make_app):
        client = _authed_client(make_app)
        res = client.post(ENDPOINT, json=_seed_body(region="ch"))
        assert res.status_code == 422
        assert "Ungültige Region" in res.json()["detail"]

    def test_region_filter_case_insensitive_over_api(self, make_app):
        client = _authed_client(make_app)
        res = client.post(ENDPOINT, json=_seed_body(region="at"))
        assert res.status_code == 200, res.text
        assert res.json()["seeded"] == 0
        res_de = client.post(ENDPOINT, json=_seed_body(region="DE"))
        assert res_de.json()["seeded"] == 13

    def test_error_path_returns_200_with_errors(self, make_app, monkeypatch):
        """A monkeypatched broken entry: 200 + errors list, never a 500."""
        entries = list(AtlasLoader().load_fixture())
        broken = replace(entries[1], price_mid=None)
        entries[1] = broken
        monkeypatch.setattr(AtlasLoader, "load_fixture", lambda self, path=None: entries)
        client = _authed_client(make_app)
        res = client.post(ENDPOINT, json=_seed_body())
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["seeded"] == 12
        assert len(body["errors"]) == 1
        assert broken.atlas_code in body["errors"][0]

    def test_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)  # no register => no session cookie
        res = client.post(ENDPOINT, json=_seed_body())
        assert res.status_code == 401
