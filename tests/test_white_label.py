"""WS-6 white-label: theme token resolution + per-tenant overrides."""

from __future__ import annotations

import uuid


class TestTokenResolution:
    def test_default_theme_is_certus(self, db_session, bootstrap_org):
        from core.branding import DEFAULT_THEME, resolve_branding

        branding = resolve_branding(db_session, bootstrap_org)
        assert branding["product_name"] == DEFAULT_THEME["product_name"]
        assert branding["theme"] == "certus"
        assert branding["colors"]["primary"] == "#1d4ed8"

    def test_named_demo_theme_via_db_row(self, db_session, bootstrap_org):
        from core.branding import DEMO_THEME, resolve_branding
        from db.models import OrgBranding

        db_session.add(OrgBranding(org_id=uuid.UUID(bootstrap_org), theme_name="demo-baumaster"))
        db_session.commit()
        branding = resolve_branding(db_session, bootstrap_org)
        assert branding["product_name"] == DEMO_THEME["product_name"] == "BauMaster Suite"
        assert branding["colors"]["primary"] == "#b45309"

    def test_sparse_override_wins_only_where_set(self, db_session, bootstrap_org):
        from core.branding import resolve_branding
        from db.models import OrgBranding

        db_session.add(
            OrgBranding(
                org_id=uuid.UUID(bootstrap_org),
                theme_name="certus",
                tokens={
                    "product_name": "Maier Bau powered by Certus",
                    "colors": {"primary": "#166534"},
                },
            )
        )
        db_session.commit()
        branding = resolve_branding(db_session, bootstrap_org)
        assert branding["product_name"] == "Maier Bau powered by Certus"
        assert branding["colors"]["primary"] == "#166534"  # overridden
        assert branding["colors"]["accent"] == "#f59e0b"  # inherited
        assert branding["logo"]["url"] == "/assets/logo-certus.svg"

    def test_unknown_theme_falls_back_to_default(self, db_session, bootstrap_org):
        from core.branding import DEFAULT_THEME, resolve_branding
        from db.models import OrgBranding

        db_session.add(OrgBranding(org_id=uuid.UUID(bootstrap_org), theme_name="does-not-exist"))
        db_session.commit()
        branding = resolve_branding(db_session, bootstrap_org)
        assert branding["product_name"] == DEFAULT_THEME["product_name"]

    def test_env_themes_extend_catalogue(self, monkeypatch):
        import json as _json

        monkeypatch.setenv(
            "CERTUS_THEMES", _json.dumps({"kunde-x": {"product_name": "Kunde X Portal"}})
        )
        from core.branding import load_themes

        themes = load_themes()
        assert themes["kunde-x"]["product_name"] == "Kunde X Portal"
        assert "certus" in themes  # built-ins survive


# --------------------------------------------------------------------------
# API level
# --------------------------------------------------------------------------
def _client(make_app):
    client = make_app()
    return client


def test_get_branding_public_shape(make_app, bootstrap_org):
    client = _client(make_app)
    client.headers.update({"X-Org-Id": bootstrap_org})
    r = client.get("/api/v1/branding")
    assert r.status_code == 200
    body = r.json()["branding"]
    for key in ("product_name", "logo", "favicon", "colors", "theme"):
        assert key in body


def test_put_requires_flag_then_applies(make_app, bootstrap_org):
    client = make_app()
    client.headers.update({"X-Org-Id": bootstrap_org})
    body = {"theme_name": "demo-baumaster", "tokens": {"product_name": "BauMaster bei Maier Bau"}}

    r = client.put("/api/v1/branding", json=body)
    assert r.status_code == 404  # flag off -> surface dark

    from core.persistence.config import CERTUS_TEST_DATABASE_URL
    from core.persistence.config import session_factory as sf
    from db.models import FeatureFlag

    with sf(CERTUS_TEST_DATABASE_URL)() as s:
        s.add(FeatureFlag(name="white_label", org_id=None, enabled=True))
        s.commit()

    r = client.put("/api/v1/branding", json=body)
    assert r.status_code == 200, r.text
    branding = r.json()["branding"]
    assert branding["product_name"] == "BauMaster bei Maier Bau"
    assert branding["theme"] == "demo-baumaster"

    # GET now reflects it
    got = client.get("/api/v1/branding").json()["branding"]
    assert got["product_name"] == "BauMaster bei Maier Bau"


def test_tenant_isolation_of_branding(make_app, bootstrap_org, db_session):
    other = str(uuid.uuid4())
    from core.branding import resolve_branding

    a = resolve_branding(db_session, bootstrap_org)["product_name"]
    b = resolve_branding(db_session, other)["product_name"]
    assert a == b == "Certus"  # no overrides anywhere yet
