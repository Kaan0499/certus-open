"""Supplier CRUD API tests (app/api/routes_suppliers.py).

The supplier router is mounted inside ``create_app`` (DB-backed, WS-1): each
request serves the default tenant's directory from Postgres, so CRUD is
exercised against the real persistence path.
"""

from __future__ import annotations

from fastapi.testclient import TestClient

VALID = {
    "name": "Belgor Bau GmbH",
    "email": "angebote@belgor-bau.example.com",
    "contact_person": "Ing. Hans Belgor",
    "phone": "+43 1 234 5678",
    "uid_number": "ATU12345678",
    "firmenbuchnummer": "FN 123456a",
    "trades": ["Baumeisterarbeiten", "Erdarbeiten"],
    "postal_code": "1010",
    "city": "Wien",
    "country": "AT",
    "languages": ["de"],
    "active": True,
    "notes": "Stammkunde",
}


def _create(client: TestClient, **overrides) -> dict:
    body = {**VALID, **overrides}
    resp = client.post("/api/v1/suppliers", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()["supplier"]


class TestCreate:
    def test_create_returns_server_owned_fields(self, make_app):
        client = make_app()
        supplier = _create(client)
        assert supplier["supplier_id"].startswith("sup_")
        assert supplier["source"] == "manual"
        assert supplier["name"] == "Belgor Bau GmbH"
        assert supplier["email"] == "angebote@belgor-bau.example.com"
        assert supplier["uid_number"] == "ATU12345678"
        assert supplier["trades"] == ["Baumeisterarbeiten", "Erdarbeiten"]

    def test_create_normalizes_uid_case(self, make_app):
        client = make_app()
        supplier = _create(client, uid_number="atu 12345678")
        assert supplier["uid_number"] == "ATU12345678"

    def test_create_rejects_supplier_id_and_source(self, make_app):
        client = make_app()
        resp = client.post("/api/v1/suppliers", json={**VALID, "supplier_id": "sup_x"})
        assert resp.status_code == 422
        resp = client.post("/api/v1/suppliers", json={**VALID, "source": "uploaded_list"})
        assert resp.status_code == 422

    def test_create_rejects_invalid_email_and_uid(self, make_app):
        client = make_app()
        assert (
            client.post("/api/v1/suppliers", json={**VALID, "email": "keine-mail"}).status_code
            == 422
        )
        assert (
            client.post("/api/v1/suppliers", json={**VALID, "uid_number": "AT12345678"}).status_code
            == 422
        )

    def test_create_rejects_missing_name(self, make_app):
        client = make_app()
        body = {k: v for k, v in VALID.items() if k != "name"}
        assert client.post("/api/v1/suppliers", json=body).status_code == 422

    def test_create_duplicate_uid_is_409(self, make_app):
        client = make_app()
        _create(client)
        resp = client.post(
            "/api/v1/suppliers",
            json={**VALID, "name": "Andere Firma GmbH", "email": "andere@firma.example.com"},
        )
        assert resp.status_code == 409
        assert "UID" in resp.json()["detail"]

    def test_create_duplicate_name_and_email_is_409(self, make_app):
        client = make_app()
        _create(client)
        resp = client.post("/api/v1/suppliers", json={**VALID, "uid_number": "ATU87654321"})
        assert resp.status_code == 409

    def test_create_case_insensitive_email_duplicate_is_409(self, make_app):
        client = make_app()
        _create(client, email="ANGEBOTE@BELGOR-BAU.EXAMPLE.COM", uid_number="ATU87654321")
        resp = client.post("/api/v1/suppliers", json=VALID)
        assert resp.status_code == 409


class TestList:
    def test_empty_list(self, make_app):
        client = make_app()
        resp = client.get("/api/v1/suppliers")
        assert resp.status_code == 200
        assert resp.json() == {"suppliers": []}

    def test_list_sorted_by_name(self, make_app):
        client = make_app()
        _create(
            client, name="Zimmerei Zwei GmbH", uid_number="ATU11111111", email="z@z.example.com"
        )
        _create(
            client, name="Baumeister Alpha GmbH", uid_number="ATU22222222", email="a@a.example.com"
        )
        resp = client.get("/api/v1/suppliers")
        names = [s["name"] for s in resp.json()["suppliers"]]
        assert names == sorted(names, key=str.lower)
        assert names[0] == "Baumeister Alpha GmbH"


class TestUpdate:
    def test_update_replaces_fields_and_preserves_identity(self, make_app):
        client = make_app()
        supplier = _create(client)
        sid = supplier["supplier_id"]
        resp = client.put(
            f"/api/v1/suppliers/{sid}",
            json={**VALID, "name": "Belgor Bau AG", "city": "Graz"},
        )
        assert resp.status_code == 200
        updated = resp.json()["supplier"]
        assert updated["supplier_id"] == sid
        assert updated["source"] == "manual"
        assert updated["name"] == "Belgor Bau AG"
        assert updated["city"] == "Graz"

    def test_update_unknown_is_404(self, make_app):
        client = make_app()
        resp = client.put("/api/v1/suppliers/sup_nope", json=VALID)
        assert resp.status_code == 404

    def test_update_onto_another_suppliers_identity_is_409(self, make_app):
        client = make_app()
        _create(client)
        other = _create(
            client, name="Zweite Firma GmbH", uid_number="ATU87654321", email="z@z.example.com"
        )
        resp = client.put(
            f"/api/v1/suppliers/{other['supplier_id']}",
            json=VALID,
        )
        assert resp.status_code == 409

    def test_update_own_identity_is_not_duplicate(self, make_app):
        client = make_app()
        supplier = _create(client)
        resp = client.put(f"/api/v1/suppliers/{supplier['supplier_id']}", json=VALID)
        assert resp.status_code == 200


class TestDelete:
    def test_delete_returns_204_and_removes(self, make_app):
        client = make_app()
        supplier = _create(client)
        resp = client.delete(f"/api/v1/suppliers/{supplier['supplier_id']}")
        assert resp.status_code == 204
        assert client.get("/api/v1/suppliers").json() == {"suppliers": []}

    def test_delete_unknown_is_404(self, make_app):
        client = make_app()
        resp = client.delete("/api/v1/suppliers/sup_nope")
        assert resp.status_code == 404
