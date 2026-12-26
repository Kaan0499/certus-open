"""Outreach API tests (app/api/routes_outreach.py).

The outreach router is mounted inside ``create_app`` (DB-backed, WS-1) and
shares the persisted pipeline store with the upload/run endpoints, so the real
HTTP flow upload -> run -> outreach -> remind is exercised end to end. Pipelines
are read back from Postgres per request, tenant-scoped.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from spec.contracts.packaging import Trade

ROOT = Path(__file__).resolve().parent.parent
ONLV = ROOT / "tests/fixtures/onlv/multi_level.onlv"

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "source": "uploaded_list",
    "email": "angebote@belgor-bau.example.com",
    "trades": [t.value for t in Trade],
}


_UPLOAD_SEQ = {"n": 0}


def _upload(client: TestClient) -> str:
    # Distinct content per upload: identical files are a 409 duplicate-upload
    # guard now (real source_file_sha dedup); these tests exercise multi-
    # PIPELINE flows, not dedup.
    _UPLOAD_SEQ["n"] += 1
    with open(ONLV, "rb") as fh:
        xml = fh.read().decode("utf-8") + f"\n<!-- upload-{_UPLOAD_SEQ['n']} -->\n"
    resp = client.post(
        "/api/v1/tenders/upload",
        files={
            "file": (f"multi_level-{_UPLOAD_SEQ['n']}.onlv", xml.encode("utf-8"), "application/xml")
        },
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["pipeline_id"]


def _dispatch(client: TestClient, pipe_id: str) -> list[str]:
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run",
        json={"suppliers": [SUPPLIER], "replies": []},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["stage"] == "dispatched"
    return resp.json()["request_ids"]


class TestEmpty:
    def test_outreach_empty_without_pipelines(self, make_app):
        client = make_app()
        resp = client.get("/api/v1/outreach")
        assert resp.status_code == 200
        assert resp.json() == {"requests": []}


class TestOverview:
    def test_outreach_lists_dispatched_requests(self, make_app):
        client = make_app()
        pipe_id = _upload(client)
        ids = _dispatch(client, pipe_id)
        assert ids

        resp = client.get("/api/v1/outreach")
        assert resp.status_code == 200
        body = resp.json()
        assert {r["request_id"] for r in body["requests"]} == set(ids)
        assert len(body["requests"]) == len(ids)

    def test_request_view_fields(self, make_app):
        client = make_app()
        pipe_id = _upload(client)
        ids = _dispatch(client, pipe_id)

        view = client.get("/api/v1/outreach").json()["requests"][0]
        assert view["request_id"] in ids
        assert view["package_id"]
        assert view["supplier_id"]
        assert view["channel"] == "email"
        assert view["status"] == "sent"
        assert view["created_at"]
        assert view["sent_at"]
        assert datetime.fromisoformat(view["due_at"])
        assert view["subject"]
        assert view["body_preview"]
        assert isinstance(view["disclosed_positions"], list)
        assert view["disclosed_positions"]

    def test_outreach_sorted_newest_first_across_pipelines(self, make_app):
        client = make_app()
        ids_1 = _dispatch(client, _upload(client))
        ids_2 = _dispatch(client, _upload(client))

        body = client.get("/api/v1/outreach").json()
        request_ids = [r["request_id"] for r in body["requests"]]
        assert len(request_ids) == len(ids_1) + len(ids_2)

        pos = {rid: i for i, rid in enumerate(request_ids)}
        assert min(pos[rid] for rid in ids_2) < max(pos[rid] for rid in ids_1)

        stamps = [r["created_at"] for r in body["requests"]]
        parsed = [datetime.fromisoformat(s) for s in stamps]
        assert parsed == sorted(parsed, reverse=True)

    def test_timestamps_are_iso_strings(self, make_app):
        client = make_app()
        _dispatch(client, _upload(client))
        view = client.get("/api/v1/outreach").json()["requests"][0]
        assert datetime.fromisoformat(view["created_at"])
        assert datetime.fromisoformat(view["sent_at"])


class TestPipelineRequests:
    def test_pipeline_requests_lists_that_pipelines_only(self, make_app):
        client = make_app()
        pipe_1 = _upload(client)
        ids_1 = _dispatch(client, pipe_1)
        pipe_2 = _upload(client)
        ids_2 = _dispatch(client, pipe_2)

        resp = client.get(f"/api/v1/pipelines/{pipe_1}/requests")
        assert resp.status_code == 200
        assert {r["request_id"] for r in resp.json()["requests"]} == set(ids_1)

        resp = client.get(f"/api/v1/pipelines/{pipe_2}/requests")
        assert {r["request_id"] for r in resp.json()["requests"]} == set(ids_2)

    def test_pipeline_requests_unknown_is_404(self, make_app):
        client = make_app()
        resp = client.get("/api/v1/pipelines/pipe_nope/requests")
        assert resp.status_code == 404
        assert "nicht gefunden" in resp.json()["detail"]


class TestRemind:
    def test_remind_returns_request_id(self, make_app):
        client = make_app()
        ids = _dispatch(client, _upload(client))
        resp = client.post(f"/api/v1/requests/{ids[0]}/remind")
        assert resp.status_code == 200
        assert resp.json() == {"request_id": ids[0]}

    def test_remind_rebuilds_outbox_when_unreachable(self, make_app, db_session_factory):
        """A persisted pipeline whose outbox is lost rebuilds it from requests.

        The surviving persistence layer never serialises the transient
        outbox into ``pipelines.state_data`` - so every reminder exercises the
        rebuild path (outbox reconstructed from ``pipeline.requests``).
        """
        client = make_app()
        pipe_id = _upload(client)
        ids = _dispatch(client, pipe_id)

        from sqlalchemy import delete

        from db.models import OutboxEntryRow

        # wipe any previously persisted envelopes for this pipeline
        with db_session_factory() as session:
            session.execute(delete(OutboxEntryRow).where(OutboxEntryRow.pipeline_id == pipe_id))
            session.commit()

        resp = client.post(f"/api/v1/requests/{ids[0]}/remind")
        assert resp.status_code == 200
        assert resp.json() == {"request_id": ids[0]}

        # ...and the rebuilt envelope is persisted again, org-scoped
        with db_session_factory() as session:
            rows = session.scalars(
                select(OutboxEntryRow).where(OutboxEntryRow.pipeline_id == pipe_id)
            ).all()
        assert any(r.request_id == ids[0] for r in rows)

    def test_remind_unknown_request_is_404(self, make_app):
        client = make_app()
        resp = client.post("/api/v1/requests/req_nope/remind")
        assert resp.status_code == 404
        assert "nicht gefunden" in resp.json()["detail"]

    def test_remind_without_any_pipeline_is_404(self, make_app):
        client = make_app()
        resp = client.post("/api/v1/requests/req_nope/remind")
        assert resp.status_code == 404
