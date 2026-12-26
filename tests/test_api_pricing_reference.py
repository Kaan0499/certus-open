"""Pricing-reference API (Wave 1): /pricing/stlb/suggest, /pricing/atlas/lookup,
/pricing/validate-bottom-up.

Read-only reference lookups over the PACKAGED fixtures (price atlas,
standard texts, bottom-up Kalkulation) - no DB rows are read or written by
the matchers, so every case here only needs a real org row whose MARKET
setting (P1b) selects the default atlas region ("de" -> "DE", "at" -> "AT").
The atlas fixture is region-gated: all entries are DE, so an AT-market org
legitimately gets a 404 (never a cross-market guess). Auth: tenant-scoped -
unauthenticated access is a 401 once JWT auth is enabled (make_app with a
jwt_secret turns ``require_auth`` on).
"""

from __future__ import annotations

JWT = "wave1-pricing-reference-0123456789ab"  # >= 32 chars, enables the auth gate
EMAIL_DE = "max.mustermann@musterbau.example.com"
NAME_DE = "Max Mustermann"
EMAIL_AT = "hans.alpen@alpenbau-demo.example.com"
NAME_AT = "Hans Alpen"
PASSWORD = "Musterbau-Demo-2026!"

ATLAS_TEXT = "Kabelbrücke auslegen"


def _kabelbruecke_entry():
    """Fixture-driven expected values (placeholder/licensed swap needs no test edits)."""
    from domains.construction.pricing_atlas.loader import AtlasLoader

    return next(e for e in AtlasLoader().load_fixture() if e.atlas_code == "EX-020-01")


def _kalkulation_build(code: str):
    from domains.construction.kalkulation import load_fixture as _load_kalkulation_fixture

    return next(b for b in _load_kalkulation_fixture().builds if b.position_code == code)


def _register(client, email: str, name: str, market: str | None = None):
    body: dict = {"name": name, "email": email, "password": PASSWORD}
    if market is not None:
        body["market"] = market
    return client.post("/api/v1/auth/register", json=body)


def _de_client(make_app):
    """An authenticated client on a DE-market org (market selects region DE)."""
    client = make_app(jwt_secret=JWT)
    resp = _register(client, EMAIL_DE, NAME_DE, market="de")
    assert resp.status_code == 201, resp.text
    return client


def _at_client(make_app):
    """An authenticated client on an AT-market org (default atlas region AT)."""
    client = make_app(jwt_secret=JWT)
    resp = _register(client, EMAIL_AT, NAME_AT, market="at")
    assert resp.status_code == 201, resp.text
    return client


class TestAtlasLookup:
    def test_kabelbruecke_matches_de_atlas_entry(self, make_app):
        """Best atlas reference for a Kabelbrücke position: code + valorized range.

        The fixture price range is NOT re-valorized (2019 predates the BPI
        table), so the fixture values travel unchanged.
        """
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/atlas/lookup",
            params={"text": ATLAS_TEXT, "unit": "m"},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        entry = _kabelbruecke_entry()
        assert body["atlas_code"] == "EX-020-01"
        assert body["unit"] == "m"
        assert body["region"] == "DE"  # default from org.market "de"
        assert body["source"] == "EXAMPLE"
        assert body["price_date"] == "2019-01-01"  # ORIGINAL reference date
        assert body["price_range"]["low"] == f"{entry.price_low:.2f}"
        assert body["price_range"]["mid"] == f"{entry.price_mid:.2f}"
        assert body["price_range"]["high"] == f"{entry.price_high:.2f}"
        assert body["match_score"] > 0.5

    def test_at_market_org_is_region_gated(self, make_app):
        """AT org defaults to region AT: no AT fixture entries => 404, no guess."""
        client = _at_client(make_app)
        res = client.get(
            "/api/v1/pricing/atlas/lookup",
            params={"text": ATLAS_TEXT, "unit": "m"},
        )
        assert res.status_code == 404, res.text
        assert "Keine Atlas-Referenz" in res.json()["detail"]

    def test_nonsense_position_is_404(self, make_app):
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/atlas/lookup",
            params={"text": "Asphaltdeckschicht AC 11 einbauen inkl. Verdichten"},
        )
        assert res.status_code == 404

    def test_blank_text_is_422(self, make_app):
        client = _de_client(make_app)
        res = client.get("/api/v1/pricing/atlas/lookup", params={"text": "   "})
        assert res.status_code == 422

    def test_invalid_region_is_422(self, make_app):
        """``region`` is validated (DE|AT|BY case-insensitive) - never ignored."""
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/atlas/lookup",
            params={"text": ATLAS_TEXT, "region": "ch"},
        )
        assert res.status_code == 422

    def test_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)  # no register => no session cookie
        res = client.get("/api/v1/pricing/atlas/lookup", params={"text": ATLAS_TEXT})
        assert res.status_code == 401


class TestStlbSuggest:
    def test_full_grammar_text_suggests_ex_w_01(self, make_app):
        """A text naming the attribute grammar clears the strict 0.85 gate.

        The response carries the DERIVED canonical description as a SUGGESTION
        only (the caller text is never rewritten here).
        """
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/stlb/suggest",
            params={
                "text": (
                    "Leitungsschlitz in Innenwand mit Nutfräse für Elektrokabel, später verputzen"
                )
            },
        )
        assert res.status_code == 200, res.text
        suggestions = res.json()
        assert any(s["stlb_code"] == "EX-W-01" and s["match_score"] >= 0.85 for s in suggestions), (
            suggestions
        )

    def test_below_strict_gate_is_empty_list(self, make_app):
        """No reference position matches a Kabelbrücke text => strict gate => empty []."""
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/stlb/suggest",
            params={"text": ATLAS_TEXT, "threshold": 0.85},
        )
        assert res.status_code == 200, res.text
        assert res.json() == []

    def test_mid_text_at_candidate_threshold_is_non_empty(self, make_app):
        """Below the 0.85 gate but above the 0.6 candidate threshold: non-empty.

        "Leitungsschlitz in Innenwand" hits the grammar keywords
        but misses enough dimensions that it stays under the strict gate.
        """
        client = _de_client(make_app)
        res = client.get(
            "/api/v1/pricing/stlb/suggest",
            params={
                "text": "Leitungsschlitz in Innenwand",
                "threshold": 0.6,
            },
        )
        assert res.status_code == 200, res.text
        suggestions = res.json()
        assert suggestions != []
        assert all(s["match_score"] >= 0.6 for s in suggestions)

    def test_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        res = client.get("/api/v1/pricing/stlb/suggest", params={"text": ATLAS_TEXT})
        assert res.status_code == 401


class TestValidateBottomUp:
    def test_kabelbruecke_reconstruction_ok(self, make_app):
        """Bottom-up rebuild from the reference rates reconstructs the stated EP.

        The 2019 example data predates the BPI table => the stated price
        travels unchanged; 15.00 sits within the 20 % deviation tolerance => OK.
        """
        client = _de_client(make_app)
        res = client.post(
            "/api/v1/pricing/validate-bottom-up",
            json={
                "position_text": "Kabelbrücke auslegen, befestigen",
                "unit": "m",
                "suggested_price": "15.00",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        build = _kalkulation_build("EX-K-01")
        assert body["status"] == "OK"
        assert body["reconstructed_price"] == f"{build.einheitspreis:.2f}"
        assert body["source"] == "EXAMPLE"
        assert body["message"] is not None

    def test_no_reference_position_is_ok_pass(self, make_app):
        """No reference => harmless OK pass, never a silent guess."""
        client = _de_client(make_app)
        res = client.post(
            "/api/v1/pricing/validate-bottom-up",
            json={
                "position_text": "Brandschutztür einbauen",
                "unit": "STK",
                "suggested_price": "450.00",
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "OK"
        assert "Keine Kalkulationsreferenz" in (body["message"] or "")

    def test_unauthenticated_is_401(self, make_app):
        client = make_app(jwt_secret=JWT)
        res = client.post(
            "/api/v1/pricing/validate-bottom-up",
            json={
                "position_text": "Kabelbrücke auslegen, befestigen",
                "unit": "m",
                "suggested_price": "15.00",
            },
        )
        assert res.status_code == 401
