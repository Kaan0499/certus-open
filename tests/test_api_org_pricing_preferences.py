"""Org pricing preferences (plan §3.2): /api/v1/org/pricing-preferences + wiring.

GET returns the RAW stored settings (nulls on a fresh org); PATCH validates
the region enum (422), trims/normalizes case, and persists. Wiring: an org
with ``default_pricing_region="AT"`` gets region AT as the atlas-lookup
DEFAULT - the DE-only fixture then 404s (never a cross-market guess), proving
the preference overrides the market-derived region.
"""

from __future__ import annotations

from sqlalchemy import select

from db.models import Organization

JWT = "org-prefs-test-secret-0123456789ab"  # >= 32 chars, enables the auth gate
EMAIL_AT = "hans.alpen@alpenbau-demo.example.com"
NAME_AT = "Hans Alpen"
EMAIL_DE = "max.mustermann@musterbau.example.com"
NAME_DE = "Max Mustermann"
PASSWORD = "Musterbau-Demo-2026!"

ATLAS_TEXT = "Kabelbrücke auslegen"


def _register(client, email: str, name: str, market: str | None = None):
    body: dict = {"name": name, "email": email, "password": PASSWORD}
    if market is not None:
        body["market"] = market
    return client.post("/api/v1/auth/register", json=body)


class TestGetDefaults:
    def test_get_defaults_are_null(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.get("/api/v1/org/pricing-preferences")
        assert r.status_code == 200, r.text
        assert r.json() == {"default_pricing_region": None, "default_atlas_source": None}

    def test_get_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert client.get("/api/v1/org/pricing-preferences").status_code == 401


class TestPatchPreferences:
    def test_patch_sets_region_and_source_and_persists(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "DE", "default_atlas_source": "EXAMPLE"},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {
            "default_pricing_region": "DE",
            "default_atlas_source": "EXAMPLE",
        }
        # persisted across GET
        assert client.get("/api/v1/org/pricing-preferences").json() == {
            "default_pricing_region": "DE",
            "default_atlas_source": "EXAMPLE",
        }

    def test_patch_invalid_region_is_422(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "ch"},
        )
        assert r.status_code == 422
        # org unchanged
        assert client.get("/api/v1/org/pricing-preferences").json() == {
            "default_pricing_region": None,
            "default_atlas_source": None,
        }

    def test_patch_normalizes_lowercase_region(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "de"},
        )
        assert r.status_code == 200, r.text
        assert r.json()["default_pricing_region"] == "DE"

    def test_patch_trims_whitespace(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": " at ", "default_atlas_source": "  "},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {
            "default_pricing_region": "AT",
            "default_atlas_source": None,  # blank source clears
        }

    def test_patch_partial_keeps_absent_field(self, make_app):
        """Merge semantics: an absent field keeps its stored value."""
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "BY", "default_atlas_source": "CUSTOM_ATLAS"},
        )
        assert r.status_code == 200, r.text
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_atlas_source": "EXAMPLE"},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {
            "default_pricing_region": "BY",
            "default_atlas_source": "EXAMPLE",
        }

    def test_patch_explicit_null_clears_field(self, make_app):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        assert (
            client.patch(
                "/api/v1/org/pricing-preferences",
                json={"default_pricing_region": "DE"},
            ).status_code
            == 200
        )
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": None},
        )
        assert r.status_code == 200, r.text
        assert r.json()["default_pricing_region"] is None

    def test_patch_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "DE"},
        )
        assert r.status_code == 401


class TestDbLevel:
    def test_organization_pricing_columns_written(self, make_app, sync_session_factory):
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_AT, NAME_AT).status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "DE", "default_atlas_source": "EXAMPLE"},
        )
        assert r.status_code == 200, r.text
        with sync_session_factory() as session:
            org = session.scalar(select(Organization).where(Organization.name == NAME_AT))
        assert org is not None
        assert org.default_pricing_region == "DE"
        assert org.default_atlas_source == "EXAMPLE"


class TestAtlasLookupWiring:
    def test_pricing_region_preference_overrides_market(self, make_app):
        """DE-market org with default_pricing_region="AT": lookup default is AT.

        Without a region param the DEFAULT region must now come from the
        preference (AT), NOT the market ("de" -> DE) - the DE-only fixture
        therefore 404s instead of matching (never a cross-market guess).
        """
        client = make_app(jwt_secret=JWT)
        assert _register(client, EMAIL_DE, NAME_DE, market="de").status_code == 201
        r = client.patch(
            "/api/v1/org/pricing-preferences",
            json={"default_pricing_region": "AT"},
        )
        assert r.status_code == 200, r.text
        res = client.get(
            "/api/v1/pricing/atlas/lookup",
            params={"text": ATLAS_TEXT, "unit": "m"},
        )
        assert res.status_code == 404, res.text
        assert "Keine Atlas-Referenz" in res.json()["detail"]
