"""Vault-fills API tests: POST /pipelines/{id}/vault-fills end to end.

Covers the HTTP surface of the vault bridge (the pure matcher and the domain
application step are covered by tests/test_pricing_bridge.py):

- wrong stage is a 409 (fills are RECONCILED-only, like apply_vault_fills);
- the /run gate pause (``gate: false``) actually reaches RECONCILED and the
  gate re-runs from there on a later /run;
- fills target ONLY still-unpriced positions; confirmed vault records enter
  as origin=HISTORICAL with the AUTHENTICATED user's email as reviewed_by;
- the new snapshot is persisted (state_data shows the HISTORICAL origin);
- status exposes ``vault_fill_available`` so the UI can show the button.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlalchemy import select

from db.models import PipelineRun, User
from db.models.vault import VaultRecord
from domains.construction.vault.repository import VaultRepository
from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

BETON = "01.01.07.03.01"  # Stahlbeton C25/30 liefern und einbauen, m3
BETONPUMPE = "01.01.07.03.02"  # Betonpumpenzuschlag, m3
GEHWEG_PA = "02.01.13.01.01"  # Pauschal fuer Gehwegpflaster, PA
PFLASTER = "Z02.01.13.01.02"  # Spezialpflaster Naturstein, m2

JWT_SECRET = "test-secret-vault-fills-0123456789abcdef"


def _suppliers_json() -> list[dict]:
    return [
        {
            "name": "Belgor Bau GmbH",
            "source": "uploaded_list",
            "email": "angebote@belgor-bau.example.com",
            "trades": [t.value for t in Trade],
        }
    ]


def _seed_record(
    db_session,
    org_id: str,
    *,
    position_text: str,
    gaeb_code: str | None,
    unit: str = "m3",
    quality: list[str] | None = None,
) -> VaultRecord:
    record = VaultRecord(
        position_text=position_text,
        gaeb_code=gaeb_code,
        unit=unit,
        price_raw=Decimal("180.00"),
        price_valorized=Decimal("185.42"),
        date=date(2025, 3, 10),
        provenance={"doc": "lv-2024.xlsx", "page": 3, "line": 12, "source": "own_lv"},
        quality=list(quality if quality is not None else ["user-confirmed"]),
    )
    VaultRepository(db_session, org_id).add(record)
    db_session.commit()
    return record


def _seed_fillable_records(db_session, org_id: str) -> None:
    """Confirmed records matching BETON (code) + PFLASTER (text), exactly the
    shapes tests/test_pricing_bridge.py feeds the pure matcher."""
    _seed_record(
        db_session,
        org_id,
        position_text="Stahlbeton C25/30 liefern und einbauen",
        gaeb_code=BETON,
        unit="m3",
    )
    _seed_record(
        db_session,
        org_id,
        position_text="Spezialpflaster Naturstein",
        gaeb_code=None,
        unit="m2",
    )


def _upload(client: TestClient) -> dict:
    resp = client.post(
        "/api/v1/tenders/upload",
        json={"xml": ONLV.read_text(encoding="utf-8"), "source_document_id": "doc_onlv_001"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_dispatch(client: TestClient, pipe_id: str) -> list[str]:
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": _suppliers_json(), "replies": []}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["request_ids"]


def _reply_leaving_gap_positions(client: TestClient, pipe_id: str, *, gate: bool) -> dict:
    """Reply to the ONE request that discloses neither BETON nor PFLASTER, so
    both land in unpriced_ids (the vault bridge's working surface)."""
    requests = client.get(f"/api/v1/pipelines/{pipe_id}/requests").json()["requests"]
    target = next(r for r in requests if not (set(r["disclosed_positions"]) & {BETON, PFLASTER}))
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": _suppliers_json(),
            "replies": [{"request_id": target["request_id"], "text_export": REPLY_TEXT}],
            "gate": gate,
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_to_reconciled_with_gaps(client: TestClient, db_session, org_id: str) -> str:
    pipe_id = _upload(client)["pipeline_id"]
    _seed_fillable_records(db_session, org_id)
    _run_dispatch(client, pipe_id)
    status = _reply_leaving_gap_positions(client, pipe_id, gate=False)
    assert status["stage"] == "reconciled", status
    return pipe_id


def _apply_fills(
    client: TestClient, pipe_id: str, reviewer: str = "hans@certus.example.com"
) -> dict:
    resp = client.post(f"/api/v1/pipelines/{pipe_id}/vault-fills", json={"reviewer": reviewer})
    assert resp.status_code == 200, resp.text
    return resp.json()


class TestVaultFillsApi:
    def test_wrong_stage_is_409(self, make_app, db_session, bootstrap_org):
        client = make_app()
        pipe_id = _upload(client)["pipeline_id"]
        _seed_fillable_records(db_session, bootstrap_org)
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/vault-fills",
            json={"reviewer": "hans@certus.example.com"},
        )
        assert resp.status_code == 409
        assert "reconciled" in resp.json()["detail"]

    def test_unknown_pipeline_404(self, make_app):
        client = make_app()
        assert client.post("/api/v1/pipelines/nope/vault-fills").status_code == 404

    def test_anonymous_without_reviewer_is_403(self, make_app, db_session, bootstrap_org):
        client = make_app()
        pipe_id = _upload(client)["pipeline_id"]
        resp = client.post(f"/api/v1/pipelines/{pipe_id}/vault-fills")
        assert resp.status_code == 403

    def test_gate_pause_reaches_reconciled_and_gate_reruns(
        self, make_app, db_session, bootstrap_org
    ):
        client = make_app()
        pipe_id = _upload(client)["pipeline_id"]
        request_ids = _run_dispatch(client, pipe_id)
        assert len(request_ids) == 3
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/run",
            json={
                "suppliers": _suppliers_json(),
                "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
                "gate": False,
            },
        )
        status = resp.json()
        assert resp.status_code == 200, resp.text
        assert status["stage"] == "reconciled"
        assert not status["unpriced_count"]
        assert status["vault_fill_available"] == 0

        gate = client.post(f"/api/v1/pipelines/{pipe_id}/run", json={"gate": True})
        assert gate.status_code == 200
        assert gate.json()["stage"] == "compliance_checked"
        assert gate.json()["vault_fill_available"] == 0

    def test_fills_only_unpriced_positions_and_counts(self, make_app, db_session, bootstrap_org):
        client = make_app()
        pipe_id = _run_to_reconciled_with_gaps(client, db_session, bootstrap_org)
        status = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()
        assert status["vault_fill_available"] == 4

        body = _apply_fills(client, pipe_id)
        assert body["filled"] == [BETON, PFLASTER]
        assert set(body["remaining_unpriced"]) == {BETONPUMPE, GEHWEG_PA}

        # a second call never re-fills already-priced positions
        again = _apply_fills(client, pipe_id)
        assert again["filled"] == []
        assert set(again["remaining_unpriced"]) == {BETONPUMPE, GEHWEG_PA}

        priced = client.get(f"/api/v1/pipelines/{pipe_id}/priced-lv")
        assert priced.status_code == 200
        positions = priced.json()["priced_lv"]["positions"]
        beton_entries = [p for p in positions if p["position_number"] == BETON]
        assert len(beton_entries) == 1, "the priced position is never duplicated"
        assert beton_entries[0]["origin"] == "historical"
        assert beton_entries[0]["reviewed_by"] == "hans@certus.example.com"
        assert beton_entries[0]["unit_price"] == "185.42"
        pflaster = next(p for p in positions if p["position_number"] == PFLASTER)
        assert pflaster["origin"] == "historical"

    def test_persistence_survives_with_historical_origin(self, make_app, db_session, bootstrap_org):
        client = make_app()
        pipe_id = _run_to_reconciled_with_gaps(client, db_session, bootstrap_org)
        _apply_fills(client, pipe_id)

        row = db_session.scalar(select(PipelineRun).where(PipelineRun.org_id == bootstrap_org))
        assert row is not None
        state = row.state_data
        assert state["stage"] == "reconciled"
        assert BETON not in state["unpriced_ids"]
        beton = next(p for p in state["priced_lv"]["positions"] if p["position_number"] == BETON)
        assert beton["origin"] == "historical"
        assert beton["reviewed_by"] == "hans@certus.example.com"

    def test_reviewer_is_the_authenticated_user_email(self, make_app, db_session):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = client.post(
            "/api/v1/auth/register",
            json={"name": "Hans", "email": "hans@certus.example.com", "password": "s3cretPassw0rt"},
        )
        assert reg.status_code == 201, reg.text
        user = db_session.scalar(select(User).where(User.email == "hans@certus.example.com"))
        assert user is not None

        pipe_id = _upload(client)["pipeline_id"]
        _seed_fillable_records(db_session, str(user.org_id))
        _run_dispatch(client, pipe_id)
        _reply_leaving_gap_positions(client, pipe_id, gate=False)

        # a client-supplied reviewer is never trusted: the authenticated
        # user's email is the reviewer (same rule as /approve)
        resp = client.post(
            f"/api/v1/pipelines/{pipe_id}/vault-fills",
            json={"reviewer": "bogus@evil.example.com"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["filled"] == [BETON, PFLASTER]
        priced = client.get(f"/api/v1/pipelines/{pipe_id}/priced-lv")
        for number in (BETON, PFLASTER):
            entry = next(
                p for p in priced.json()["priced_lv"]["positions"] if p["position_number"] == number
            )
            assert entry["origin"] == "historical"
            assert entry["reviewed_by"] == "hans@certus.example.com"

    def test_unauthenticated_is_401_when_auth_enabled(self, make_app):
        client = make_app(jwt_secret=JWT_SECRET, require_auth=True)
        reg = client.post(
            "/api/v1/auth/register",
            json={"name": "Hans", "email": "solo@certus.example.com", "password": "s3cretPassw0rt"},
        )
        assert reg.status_code == 201
        client.cookies.clear()
        resp = client.post("/api/v1/pipelines/pipe_whatever/vault-fills")
        assert resp.status_code == 401

    def test_status_vault_fill_available_tracks_remaining_unpriced(
        self, make_app, db_session, bootstrap_org
    ):
        client = make_app()
        pipe_id = _run_to_reconciled_with_gaps(client, db_session, bootstrap_org)
        status = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()
        assert status["vault_fill_available"] == 4
        _apply_fills(client, pipe_id)
        status = client.get(f"/api/v1/pipelines/{pipe_id}/status").json()
        assert status["stage"] == "reconciled", "the fill must not transition the stage"
        assert status["vault_fill_available"] == 2
        assert status["unpriced_count"] == 2
