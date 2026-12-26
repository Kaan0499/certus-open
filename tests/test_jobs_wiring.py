"""Phase B1 (roadmap hardening): the async jobs wiring is properly connected.

Proves the previously-dead WS-P6 infrastructure end to end:

1. Router mounted in the REAL app: POST /tenders/{id}/replies -> 202 +
   job_id, GET /jobs/{id} -> queued state. The synchronous /run flow stays
   the default; nothing switches to the queue here.
2. Tenant scoping (the old router was "intentionally unauthenticated"):
   a reply POST for another tenant's tender is a hard 404, a foreign poll
   of the job is a hard 404, and anonymous callers are a 401 once JWT auth
   is enabled — the same convention as every sibling route.
3. Worker deps wired: without a model_call the job fails loudly (designed
   guard); with a stub model_call it succeeds; the DB-backed resolvers
   (``build_db_resolvers``) resolve the dispatched PriceRequest (by id OR
   token) and the LV positions from the durable outbox + pipeline snapshot,
   proven against the real Postgres through the real API flow.
"""

from __future__ import annotations

import json
import uuid

import pytest
from fastapi.testclient import TestClient

from app.jobs import InMemoryJobStore, InMemoryQuoteSink, Job, JobQueue, JobState
from app.jobs.worker import build_db_resolvers, build_worker
from core.persistence.config import CERTUS_TEST_DATABASE_URL
from spec.contracts.packaging import Trade
from tests.test_jobs import (
    _P1_L8,
    POSITIONS,
    REPLY_TXT,
    TOKEN,
    _line,
    _model_call,
    _proposal,
)
from tests.test_t10_orchestrator import ONLV, fake_rulebook_factory, prompt_driven_model_call

JWT_SECRET = "0123456789abcdef0123456789abcdef_jobs"
ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


def _suppliers_json() -> list[dict]:
    return [
        {
            "name": "Belgor Bau GmbH",
            "source": "uploaded_list",
            "email": "angebote@belgor-bau.example.com",
            "trades": [t.value for t in Trade],
        }
    ]


def _upload(client: TestClient, *, headers: dict | None = None) -> dict:
    resp = client.post(
        "/api/v1/tenders/upload",
        json={"xml": ONLV.read_text(encoding="utf-8"), "source_document_id": "doc_onlv_001"},
        headers=headers or {},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def _dispatch(client: TestClient, pipe_id: str) -> list[str]:
    resp = client.post(
        f"/api/v1/pipelines/{pipe_id}/run", json={"suppliers": _suppliers_json(), "replies": []}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["request_ids"]


# ---------------------------------------------------------------------------
# 1. Router mounted in the real app: 202 + job id + polling
# ---------------------------------------------------------------------------


def test_replies_enqueue_and_poll_via_app(make_app) -> None:
    client = make_app()
    pipe_id = _upload(client)["pipeline_id"]

    resp = client.post(
        f"/api/v1/tenders/{pipe_id}/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
    )
    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["status"] == "queued"
    assert body["job_id"].startswith("job_")

    status = client.get(f"/api/v1/jobs/{body['job_id']}")
    assert status.status_code == 200
    job = status.json()
    assert job["job_id"] == body["job_id"]
    assert job["kind"] == "docling_ingest"
    assert job["state"] == "queued"
    assert job["progress"] == 0.0

    # enqueue validation is preserved behind auth
    empty = client.post(f"/api/v1/tenders/{pipe_id}/replies", json={})
    assert empty.status_code == 422

    unknown_job = client.get("/api/v1/jobs/job_nope")
    assert unknown_job.status_code == 404


# ---------------------------------------------------------------------------
# 2. Tenant scoping: cross-org is a hard 404, anonymous is a 401
# ---------------------------------------------------------------------------


def test_replies_are_tenant_scoped(make_app) -> None:
    client = make_app()
    pipe_id = _upload(client, headers={"X-Tenant-Id": ORG_A})["pipeline_id"]

    foreign = client.post(
        f"/api/v1/tenders/{pipe_id}/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
        headers={"X-Tenant-Id": ORG_B},
    )
    assert foreign.status_code == 404, foreign.text

    owner = client.post(
        f"/api/v1/tenders/{pipe_id}/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
        headers={"X-Tenant-Id": ORG_A},
    )
    assert owner.status_code == 202, owner.text
    job_id = owner.json()["job_id"]

    # Job polling leaks no existence across orgs either.
    assert client.get(f"/api/v1/jobs/{job_id}", headers={"X-Tenant-Id": ORG_B}).status_code == 404
    assert client.get(f"/api/v1/jobs/{job_id}", headers={"X-Tenant-Id": ORG_A}).status_code == 200


@pytest.fixture()
def jwt_client(db_session_factory, sync_session_factory, db_isolation, tmp_path) -> TestClient:
    """TestClient over a JWT-enabled app (require_auth on), like production."""
    from app.api import create_app

    return TestClient(
        create_app(
            model_call=prompt_driven_model_call,
            rulebook_call=fake_rulebook_factory(True),
            ledger_path=tmp_path / "ledger.jsonl",
            session_factory=db_session_factory,
            auth_session_factory=sync_session_factory,
            jwt_secret=JWT_SECRET,
            require_auth=True,
            default_org_id=db_isolation,
            dataset_root=tmp_path / "datasets",
        )
    )


def test_replies_unauthenticated_is_401_in_jwt_mode(jwt_client: TestClient) -> None:
    """Anonymous callers are a 401 on BOTH jobs endpoints in JWT mode."""
    anon_post = jwt_client.post("/api/v1/tenders/pipe_x/replies", json={"text_export": REPLY_TXT})
    assert anon_post.status_code == 401, anon_post.text
    assert anon_post.json()["detail"] == "Nicht angemeldet."
    assert jwt_client.get("/api/v1/jobs/job_x").status_code == 401

    # A logged-in user (own fresh org) passes the guard against own tender.
    reg = jwt_client.post(
        "/api/v1/auth/register",
        json={
            "name": "Jobs Probe",
            "email": f"jobs-{uuid.uuid4().hex[:8]}@example.com",
            "password": "Passwort123",
        },
    )
    assert reg.status_code == 201, reg.text
    pipe_id = _upload(jwt_client)["pipeline_id"]
    ok = jwt_client.post(
        f"/api/v1/tenders/{pipe_id}/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
    )
    assert ok.status_code == 202, ok.text


# ---------------------------------------------------------------------------
# 3. Worker deps wired: loud failure without model_call, success with a stub
# ---------------------------------------------------------------------------


def test_worker_without_model_call_fails_loudly() -> None:
    store = InMemoryJobStore()
    queue = JobQueue()
    job = Job(
        kind="docling_ingest",
        payload={"tender_id": "tender-1", "text_export": REPLY_TXT, "request_id": "req-1"},
    )
    store.create_job(job)
    queue.enqueue(job.job_id)
    claimed = queue.claim(timeout=1.0)
    assert claimed == job.job_id

    request = _request_stub()
    worker = build_worker(
        store=store,
        queue=queue,
        quote_sink=InMemoryQuoteSink(),
        model_call=None,  # the standalone main() wiring leaves it None without an API key
        request_resolver=lambda _rid: request,
        lv_position_resolver=lambda _tid: list(POSITIONS),
    )
    final = worker.process_one(job.job_id)
    assert final is not None
    assert final.state == JobState.FAILED
    assert "no model_call configured" in (final.error or "")


def test_worker_with_stub_model_call_succeeds() -> None:
    store = InMemoryJobStore()
    queue = JobQueue()
    request = _request_stub()
    job = Job(
        kind="docling_ingest",
        payload={"tender_id": "tender-1", "text_export": REPLY_TXT, "request_id": "req-1"},
    )
    store.create_job(job)
    queue.enqueue(job.job_id)

    proposal = _proposal(
        lines=[
            _line(
                "p1-L8",
                _P1_L8,
                "01.01.03.01.01",
                "8.50",
                quantity="250.000",
                unit="m3",
                line_total="2125.00",
                page=1,
                clause="L8",
            ),
        ]
    )
    worker = build_worker(
        store=store,
        queue=queue,
        quote_sink=InMemoryQuoteSink(),
        model_call=_model_call(proposal),
        request_resolver=lambda _rid: request,
        lv_position_resolver=lambda _tid: list(POSITIONS),
    )
    final = worker.process_one(job.job_id)
    assert final is not None
    assert final.state == JobState.SUCCEEDED
    assert final.progress == 1.0
    assert json.loads(final.result)["grounded_lines"] == 1


# ---------------------------------------------------------------------------
# 4. DB-backed resolvers (the standalone wiring) against the real API flow
# ---------------------------------------------------------------------------


def test_db_resolvers_resolve_dispatched_request_and_positions(make_app) -> None:
    client = make_app()
    pipe_id = _upload(client)["pipeline_id"]
    request_ids = _dispatch(client, pipe_id)
    assert request_ids

    request_resolver, lv_position_resolver = build_db_resolvers(CERTUS_TEST_DATABASE_URL)

    request = request_resolver(request_ids[0])
    assert request is not None
    assert request.request_id == request_ids[0]

    # The supplier token resolves the same dispatched request (T05 accepts it).
    by_token = request_resolver(request.token)
    assert by_token is not None
    assert by_token.request_id == request_ids[0]
    assert request_resolver("req_unknown") is None

    positions = lv_position_resolver(pipe_id)
    assert [p.position_number for p in positions] == [p.position_number for p in POSITIONS]
    # Unknown pipeline -> no positions (the handler then fails loudly on the
    # empty set instead of producing an empty quote).
    assert lv_position_resolver("pipe_unknown") == []


def test_async_reply_path_end_to_end(make_app) -> None:
    """POST replies -> poll queued -> in-process worker (DB resolvers) -> succeeded.

    The standalone worker cannot see the API's in-process queue without Redis,
    so this drives the worker over ``app.state.job_store``/``job_queue`` —
    exactly the documented no-Redis in-process path.
    """
    client = make_app()
    app = client.app
    pipe_id = _upload(client)["pipeline_id"]
    request_ids = _dispatch(client, pipe_id)

    request_resolver, lv_position_resolver = build_db_resolvers(CERTUS_TEST_DATABASE_URL)
    # The Erdbau request discloses 01.01.03.01.01; price exactly that line.
    dispatched = next(
        r
        for r in (request_resolver(rid) for rid in request_ids)
        if r is not None and "01.01.03.01.01" in (r.disclosed_positions or [])
    )
    resp = client.post(
        f"/api/v1/tenders/{pipe_id}/replies",
        json={"text_export": REPLY_TXT, "request_id": dispatched.request_id},
    )
    assert resp.status_code == 202, resp.text
    job_id = resp.json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}").json()["state"] == "queued"

    proposal = _proposal(
        lines=[
            _line(
                "p1-L8",
                _P1_L8,
                "01.01.03.01.01",
                "8.50",
                quantity="250.000",
                unit="m3",
                line_total="2125.00",
                page=1,
                clause="L8",
            ),
        ]
    )
    proposal["token"] = dispatched.token

    worker = build_worker(
        store=app.state.job_store,
        queue=app.state.job_queue,
        quote_sink=InMemoryQuoteSink(),
        model_call=_model_call(proposal),
        request_resolver=request_resolver,
        lv_position_resolver=lv_position_resolver,
    )
    claimed = worker.queue.claim(timeout=1.0)
    assert claimed == job_id
    final = worker.process_one(job_id)
    assert final is not None
    assert final.state == JobState.SUCCEEDED, final.error
    result = json.loads(final.result or "{}")
    assert result["status"] == "succeeded"
    assert result["grounded_lines"] == 1
    assert result["quote_id"]

    # The API polling surface reflects the worker's outcome.
    status = client.get(f"/api/v1/jobs/{job_id}").json()
    assert status["state"] == "succeeded"
    assert status["result"]["grounded_lines"] == 1


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _request_stub():
    """A dispatched-looking PriceRequest for the stubbed unit tests."""
    from datetime import datetime

    from spec.contracts.supplier import PriceRequest, RequestChannel, RequestStatus

    return PriceRequest(
        request_id="req-1",
        tender_id="tender-1",
        package_id="pkg-1",
        supplier_id="sup-1",
        token=TOKEN,
        channel=RequestChannel.EMAIL,
        status=RequestStatus.SENT,
        created_at=datetime.fromisoformat("2026-07-25T08:00:00+00:00"),
        sent_at=datetime.fromisoformat("2026-07-28T10:00:00+00:00"),
        disclosed_positions=[p.position_number for p in POSITIONS],
    )
