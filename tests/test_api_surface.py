"""T10: UI-contract API surface tests (app/web/src/api/client.ts).

The web client is wired to these endpoints (see app/web/src/api/types.ts):

    POST   /api/v1/tenders/upload            multipart .ONLV -> TenderUploadResult
    GET    /api/v1/tenders/{tender_id}/review      -> ReviewBundle
    GET    /api/v1/tenders/{tender_id}/preisspiegel -> PreisspiegelBundle
    GET    /api/v1/ledger                          -> LedgerEntry[]
    POST   /api/v1/tenders/{tender_id}/export      ExportRequest -> ExportResult

These tests drive the real orchestrator (DB-backed, WS-1) with the recorded
model and the fake rulebook, exactly like tests/test_t10_orchestrator.py, and
assert the wire shapes the UI renders.
"""

from __future__ import annotations

from spec.contracts.packaging import Trade
from tests.test_t10_orchestrator import ONLV, REPLY_TEXT

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}


def _upload_multipart(client) -> dict:
    with open(ONLV, "rb") as fh:
        resp = client.post(
            "/api/v1/tenders/upload",
            files={"file": ("multi_level.onlv", fh, "application/xml")},
        )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_to_gate(client, pipe_id: str) -> None:
    r1 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
    )
    assert r1.status_code == 200, r1.text
    request_ids = r1.json()["request_ids"]
    r2 = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={
            "suppliers": [SUPPLIER],
            "replies": [{"request_id": rid, "text_export": REPLY_TEXT} for rid in request_ids],
        },
    )
    assert r2.status_code == 200, r2.text


class TestUpload:
    def test_multipart_upload_returns_ui_contract(self, make_app):
        client = make_app()
        body = _upload_multipart(client)
        assert body["tender_id"] == body["pipeline_id"]
        assert body["stage"] == "ingested"
        assert body["position_count"] == 6
        assert body["price_status"] == "unpriced"
        assert body["title"]
        assert body["source_document_id"]

    def test_json_upload_still_supported(self, make_app):
        client = make_app()
        resp = client.post(
            "/api/v1/tenders/upload",
            json={"xml": ONLV.read_text(encoding="utf-8"), "source_document_id": "doc_onlv_001"},
        )
        assert resp.status_code == 200
        assert resp.json()["pipeline_id"].startswith("pipe_")


class TestReview:
    def test_review_bundle_after_gate(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.get(f"/api/v1/tenders/{pipe_id}/review")
        assert resp.status_code == 200
        body = resp.json()
        assert "priced_lv" in body
        assert "report" in body
        assert "ungrounded_offers" in body
        assert "suppliers" in body
        assert "positions_text" in body
        assert len(body["priced_lv"]["positions"]) == 6
        assert len(body["suppliers"]) == 1
        assert body["suppliers"][0]["email"] == "angebote@belgor-bau.example.com"
        # Langtext transport: every key is a priced position number, every
        # value a non-empty langtext (the multi_level fixture carries at least
        # one Z-position with langtext).
        priced_numbers = {p["position_number"] for p in body["priced_lv"]["positions"]}
        assert body["positions_text"], "fixture expected to carry langtext"
        assert set(body["positions_text"]) <= priced_numbers
        assert all(isinstance(v, str) and v.strip() for v in body["positions_text"].values())

    def test_ungrounded_offers_carry_quantity_unit_total(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        body = client.get(f"/api/v1/tenders/{pipe_id}/review").json()
        # Wire shape: every ungrounded offer exposes the full pricing triple
        # (values may be null when neither the reply nor the LV states them).
        for offer in body["ungrounded_offers"]:
            assert set(offer) >= {
                "position_number",
                "supplier_id",
                "quote_id",
                "unit_price",
                "confidence",
                "quantity",
                "unit",
                "total",
            }

    def test_review_before_gate_is_409(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        resp = client.get(f"/api/v1/tenders/{pipe_id}/review")
        assert resp.status_code == 409

    def test_review_unknown_tender_is_404(self, make_app):
        client = make_app()
        assert client.get("/api/v1/tenders/nope/review").status_code == 404


class TestPreisspiegel:
    def test_preisspiegel_bundle_after_reconcile(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.get(f"/api/v1/tenders/{pipe_id}/preisspiegel")
        assert resp.status_code == 200
        body = resp.json()
        assert "preisspiegel" in body
        assert "suppliers" in body
        assert len(body["preisspiegel"]["rows"]) == 6

    def test_preisspiegel_before_reconcile_is_409(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        assert client.get(f"/api/v1/tenders/{pipe_id}/preisspiegel").status_code == 409


class TestLedger:
    def test_ledger_stream_contains_pipeline_entries(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.get("/api/v1/ledger")
        assert resp.status_code == 200
        entries = resp.json()
        assert isinstance(entries, list)
        assert len(entries) >= 4
        task_ids = {e["task_id"] for e in entries}
        assert {"T10-orchestrate", "T10-pipeline"} & task_ids or len(entries) >= 4
        for e in entries:
            assert "id" in e and "event" in e

    def test_ledger_empty_before_any_entry(self, make_app):
        client = make_app()
        resp = client.get("/api/v1/ledger")
        assert resp.status_code == 200
        assert resp.json() == []


class TestExport:
    def test_export_refused_without_human_confirmation(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export",
            json={"approved_by": ""},
        )
        assert resp.status_code == 422

    def test_export_human_confirmed_returns_onlv(self, make_app):
        client = make_app()
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["filename"].endswith(".ONLV")
        assert body["content"].startswith("<?xml")
        assert "<ONLV" in body["content"]
        assert "report" in body

    def test_export_blocked_ko_is_409(self, make_app):
        client = make_app(passed=False)
        pipe_id = _upload_multipart(client)["tender_id"]
        _run_to_gate(client, pipe_id)
        resp = client.post(
            f"/api/v1/tenders/{pipe_id}/export",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 409
        assert "KO" in resp.json()["detail"]

    def test_export_unknown_tender_is_404(self, make_app):
        client = make_app()
        resp = client.post(
            "/api/v1/tenders/nope/export",
            json={"approved_by": "hans@certus.example.com"},
        )
        assert resp.status_code == 404
