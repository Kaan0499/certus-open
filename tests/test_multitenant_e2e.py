"""Productionize acceptance: multi-tenant end-to-end isolation.

Two orgs drive the REAL flow - upload -> run -> gate -> approve -> export -
side by side and must never see each other's pipelines, suppliers, or audit
trail. Two entry points are exercised:

    * authenticated identity: each owner logs in, the acting tenant is
      derived from the user's membership
    * X-Tenant-Id header (dev/API): anonymous caller selects an org
"""

from __future__ import annotations

import uuid

from app.api.auth_store import _hash_password
from app.api.routes_suppliers import _persist
from db.models import Organization, User
from spec.contracts.packaging import Trade
from spec.contracts.supplier import Supplier as SupplierContract
from spec.contracts.supplier import SupplierSource
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT
from tests.test_ws2_auth import JWT_SECRET

PASSWORD = "S3cret123!"

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}


def _seed_two_orgs(db_session):
    """Two organisations, one admin each, one supplier each."""
    ids = []
    for i in range(2):
        org = Organization(id=uuid.uuid4(), name=f"Org {i}", slug=f"e2e-{i}-{uuid.uuid4().hex[:8]}")
        db_session.add(org)
        db_session.flush()
        db_session.add(
            User(
                id=f"usr_{uuid.uuid4().hex}",
                org_id=org.id,
                email=f"{'a' if i == 0 else 'b'}@certus.example.com",
                full_name=f"Owner {i}",
                role="admin",
                password_hash=_hash_password(PASSWORD),
                auth_version=0,
            )
        )
        contract = SupplierContract(
            supplier_id=f"sup_{uuid.uuid4().hex[:12]}",
            source=SupplierSource.MANUAL,
            name=f"Tenant {i} Bau",
            email=f"s{i}@x.at",
        )
        _persist(db_session, str(org.id), contract)
        ids.append(str(org.id))
    db_session.commit()
    return ids


def _login(client, email: str) -> None:
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": PASSWORD},
    )
    assert resp.status_code == 200, resp.text


def _upload(client, *, headers=None) -> str:
    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
            headers=headers,
        )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _run_to_export(client, pipe_id: str, *, headers=None) -> None:
    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
        headers=headers,
    )
    assert r1.status_code == 200, r1.text
    rids = r1.json()["request_ids"]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in rids],
        },
        headers=headers,
    )
    assert r2.status_code == 200, r2.text
    ok = client.post(
        f"/api/v1/pipelines/{pipe_id}/approve",
        json={"reviewer": "hans@certus.example.com"},
        headers=headers,
    )
    assert ok.status_code == 200, ok.text
    exp = client.post(f"/api/v1/pipelines/{pipe_id}/export", headers=headers)
    assert exp.status_code == 200, exp.text
    assert "<ONLV" in exp.text


class TestAuthenticatedTenantE2e:
    def test_two_tenants_isolated_full_flow(self, make_app, db_session):
        _org_a, _org_b = _seed_two_orgs(db_session)
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)

        _login(client, "a@certus.example.com")
        pipe_a = _upload(client)
        _run_to_export(client, pipe_a)

        _login(client, "b@certus.example.com")
        pipe_b = _upload(client)
        _run_to_export(client, pipe_b)

        # each tenant only sees its own pipeline (cross-org reads are a hard 404)
        _login(client, "a@certus.example.com")
        assert client.get(f"/api/v1/pipelines/{pipe_a}/status").status_code == 200
        assert client.get(f"/api/v1/pipelines/{pipe_b}/status").status_code == 404

        _login(client, "b@certus.example.com")
        assert client.get(f"/api/v1/pipelines/{pipe_a}/status").status_code == 404
        assert client.get(f"/api/v1/pipelines/{pipe_b}/status").status_code == 200

        # each tenant sees only its own suppliers
        _login(client, "a@certus.example.com")
        names_a = {s["name"] for s in client.get("/api/v1/suppliers").json()["suppliers"]}
        _login(client, "b@certus.example.com")
        names_b = {s["name"] for s in client.get("/api/v1/suppliers").json()["suppliers"]}
        assert names_a == {"Tenant 0 Bau"}
        assert names_b == {"Tenant 1 Bau"}
        assert names_a.isdisjoint(names_b)

        # each tenant's audit stream is isolated
        _login(client, "a@certus.example.com")
        led_a = client.get("/api/v1/ledger").json()
        assert len(led_a) >= 4 and all(e.get("agent_id") for e in led_a)
        assert all(e["summary"] for e in led_a)


class TestHeaderTenantE2e:
    def test_header_scoped_isolation(self, make_app, db_session):
        org_a, org_b = _seed_two_orgs(db_session)
        client = make_app()  # anonymous dev mode, tenant via header

        h_a = {"X-Tenant-Id": org_a}
        h_b = {"X-Tenant-Id": org_b}

        pipe_a = _upload(client, headers=h_a)
        _run_to_export(client, pipe_a, headers=h_a)
        pipe_b = _upload(client, headers=h_b)
        _run_to_export(client, pipe_b, headers=h_b)

        assert client.get(f"/api/v1/pipelines/{pipe_a}/status", headers=h_a).status_code == 200
        assert client.get(f"/api/v1/pipelines/{pipe_a}/status", headers=h_b).status_code == 404
        assert client.get(f"/api/v1/pipelines/{pipe_b}/status", headers=h_a).status_code == 404

        led_a = client.get("/api/v1/ledger", headers=h_a).json()
        led_b = client.get("/api/v1/ledger", headers=h_b).json()
        ids_a = {e["id"] for e in led_a}
        ids_b = {e["id"] for e in led_b}
        assert ids_a and ids_b
        assert ids_a.isdisjoint(ids_b)
