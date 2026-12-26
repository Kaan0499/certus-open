"""B4 acceptance: the X-Tenant-Id dev stub is explicit opt-in.

``app/api/deps.py`` honors an unauthenticated caller's ``X-Tenant-Id`` /
``X-Org-Id`` header ONLY when ``CERTUS_ALLOW_HEADER_TENANT=1`` (dev/standalone
opt-in). Covers:

    1. env unset (fail-safe default): the header is IGNORED - an anonymous
       request resolves the app's default tenant, exactly as before
    2. env =1: the header is honored (the documented dev/standalone mode)
    3. authenticated requests: the membership tenant ALWAYS wins - the header
       never overrides it, with the flag on AND off

The suite itself opts in globally (tests/conftest.py) because dozens of
dev-mode cases select their org via the header; these tests pin both env
states explicitly via monkeypatch so the default cannot silently regress.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from db.models import User

JWT_SECRET = "0123456789abcdef0123456789abcdef_b4"
PASSWORD = "Geheim123!"


def _seed_supplier(db_session, org_id: str, name: str) -> str:
    """One org-scoped supplier row, the way a second customer's data exists."""
    from app.api.routes_suppliers import _persist
    from spec.contracts.supplier import Supplier as SupplierContract
    from spec.contracts.supplier import SupplierSource

    supplier_id = f"sup_{uuid.uuid4().hex[:12]}"
    _persist(
        db_session,
        org_id,
        SupplierContract(
            supplier_id=supplier_id,
            source=SupplierSource.MANUAL,
            name=name,
            email="angebote@example.example.com",
        ),
    )
    db_session.commit()
    return supplier_id


def _supplier_names(client, headers: dict | None = None) -> set[str]:
    resp = client.get("/api/v1/suppliers", headers=headers or {})
    assert resp.status_code == 200, resp.text
    return {s["name"] for s in resp.json()["suppliers"]}


class TestHeaderOptIn:
    def test_env_unset_header_is_ignored_falls_back_to_default_tenant(
        self, make_app, db_session, bootstrap_org, monkeypatch
    ):
        monkeypatch.delenv("CERTUS_ALLOW_HEADER_TENANT", raising=False)
        # A second "customer" org with its own supplier row (auto-created by
        # _persist) - a forged header must NOT reach it.
        foreign_org = str(uuid.uuid4())
        _seed_supplier(db_session, foreign_org, "Fremd Bau GmbH")
        _seed_supplier(db_session, bootstrap_org, "Bootstrap Bau GmbH")

        client = make_app()  # anonymous dev app, default_org_id = bootstrap_org
        body = _supplier_names(client, headers={"X-Tenant-Id": foreign_org})
        # Header ignored: the request resolved the DEFAULT tenant ...
        assert body == {"Bootstrap Bau GmbH"}
        # ... identical to a request without any header.
        assert _supplier_names(client) == {"Bootstrap Bau GmbH"}

    def test_env_set_header_is_honored(self, make_app, db_session, bootstrap_org, monkeypatch):
        monkeypatch.setenv("CERTUS_ALLOW_HEADER_TENANT", "1")
        foreign_org = str(uuid.uuid4())
        _seed_supplier(db_session, foreign_org, "Fremd Bau GmbH")
        _seed_supplier(db_session, bootstrap_org, "Bootstrap Bau GmbH")

        client = make_app()
        # Header honored: anonymous caller selects the foreign org ...
        assert _supplier_names(client, headers={"X-Tenant-Id": foreign_org}) == {"Fremd Bau GmbH"}
        # ... and the X-Org-Id alias works the same way.
        assert _supplier_names(client, headers={"X-Org-Id": foreign_org}) == {"Fremd Bau GmbH"}
        # No header -> default tenant, as always.
        assert _supplier_names(client) == {"Bootstrap Bau GmbH"}

    def test_blank_or_zero_env_is_ignored(self, make_app, db_session, bootstrap_org, monkeypatch):
        for value in ("", "0", "true", "yes"):
            monkeypatch.setenv("CERTUS_ALLOW_HEADER_TENANT", value)
            foreign_org = str(uuid.uuid4())
            _seed_supplier(db_session, foreign_org, "Fremd Bau GmbH")
            _seed_supplier(db_session, bootstrap_org, "Bootstrap Bau GmbH")
            client = make_app()
            assert _supplier_names(client, headers={"X-Tenant-Id": foreign_org}) == {
                "Bootstrap Bau GmbH"
            }, f"CERTUS_ALLOW_HEADER_TENANT={value!r} must not enable the header"


class TestAuthenticatedHeaderNeverOverrides:
    def test_membership_tenant_wins_header(self, make_app, db_session, monkeypatch):
        # Invariant holds in BOTH env states: identity beats any client header.
        for flag in (None, "1"):
            if flag is None:
                monkeypatch.delenv("CERTUS_ALLOW_HEADER_TENANT", raising=False)
            else:
                monkeypatch.setenv("CERTUS_ALLOW_HEADER_TENANT", flag)
            email = f"hana-{uuid.uuid4().hex[:8]}@certus.example.com"
            client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
            register = client.post(
                "/api/v1/auth/register",
                json={"name": "Hana", "email": email, "password": PASSWORD},
            )
            assert register.status_code == 201, register.text
            user = db_session.scalar(select(User).where(User.email == email))
            assert user is not None
            own_org = str(user.org_id)
            own_supplier = _seed_supplier(db_session, own_org, "Eigen Bau GmbH")
            stranger_org = str(uuid.uuid4())
            _seed_supplier(db_session, stranger_org, "Fremd Bau GmbH")

            resp = client.get("/api/v1/suppliers", headers={"X-Tenant-Id": stranger_org})
            assert resp.status_code == 200, resp.text
            # The forged header for another org NEVER wins over membership.
            assert {s["supplier_id"] for s in resp.json()["suppliers"]} == {own_supplier}
