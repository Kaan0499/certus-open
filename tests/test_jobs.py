"""WS-P6: jobs tests.

Proves:

1. full enqueue -> worker-process -> persist cycle for the REAL
   ``response_ingest`` extractor (injected model_call, no ML runtime)
2. grounding is preserved exactly: a line whose citation is absent comes out
   UNGROUNDED (in the ExtractionResult), never a grounded quote line, and is
   never dropped
3. the docling-unavailable path: a raw_path job without the docling ML stack
   ends ``blocked`` with ``docling_unavailable_on_worker``
4. JsonFileJobStore survives a simulated restart (re-instantiate against
   the same directory)
5. the API router: POST /tenders/{id}/replies -> 202 + job_id; GET
   /jobs/{job_id} -> status + progress
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.jobs import (
    DoclingUnavailableError,
    InMemoryJobStore,
    InMemoryQuoteSink,
    Job,
    JobQueue,
    JobState,
    JsonFileJobStore,
    build_jobs_router,
    docling_ingest,
)
from app.jobs.worker import build_worker
from domains.construction.parser_onlv import parse_onlv
from spec.contracts.supplier import PriceRequest, RequestChannel, RequestStatus

REPO = Path(__file__).resolve().parents[1]
ONLV = (REPO / "tests" / "fixtures" / "onlv" / "multi_level.onlv").read_text(encoding="utf-8")
REPLY_TXT = (REPO / "tests" / "fixtures" / "replies" / "reply_pdf_dump.txt").read_text(
    encoding="utf-8"
)

TENDER_ID = "tender-1"
PACKAGE_ID = "pkg-1"
SUPPLIER_ID = "sup-1"
#: 32-char opaque token for the PriceRequest (matches nothing in the fixture
#: text — the extractor compares model output token vs PriceRequest token).
TOKEN = "Xy8Zw3Vn6Qa1Lm4Ks7Rt2Ue5Fh9Gd3Wb"
PDF_SRC = "src_pdf_reply_0001"  # must match the fixture's source_document_id


def _positions() -> list:
    return parse_onlv(ONLV, "doc_onlv_001").tender.positions


POSITIONS = _positions()
DISCLOSED = [p.position_number for p in POSITIONS]


def _request(
    token: str = TOKEN,
    request_id: str = "req-1",
    *,
    sent_at: str = "2026-07-28T10:00:00+00:00",
) -> PriceRequest:
    return PriceRequest(
        request_id=request_id,
        tender_id=TENDER_ID,
        package_id=PACKAGE_ID,
        supplier_id=SUPPLIER_ID,
        token=token,
        channel=RequestChannel.EMAIL,
        status=RequestStatus.SENT,
        created_at=datetime.fromisoformat("2026-07-25T08:00:00+00:00"),
        sent_at=datetime.fromisoformat(sent_at),
        disclosed_positions=list(DISCLOSED),
    )


def _model_call(proposal: dict):
    calls = {"n": 0}

    def model_call(system: str, user: str) -> str:
        calls["n"] += 1
        return json.dumps(proposal, ensure_ascii=False)

    model_call.calls = calls  # type: ignore[attr-defined]
    return model_call


def _line(
    raw_line_id: str,
    source_text: str,
    position_number,
    unit_price,
    *,
    quantity=None,
    unit=None,
    line_total=None,
    confidence=0.95,
    page=None,
    clause=None,
):
    """Build one LineDraft-shaped dict. ``source_text`` must be the VERBATIM
    fixture line so the extractor's anchor/snippet verification passes."""
    citation = None
    if page is not None or clause is not None:
        citation = {
            "source_document_id": PDF_SRC,
            "page": page,
            "clause": clause,
            "snippet": source_text,
        }
    return {
        "raw_line_id": raw_line_id,
        "source_text": source_text,
        "position_number": position_number,
        "unit_price": unit_price,
        "quantity": quantity,
        "unit": unit,
        "line_total": line_total,
        "lead_time_days": None,
        "alternative": False,
        "confidence": confidence,
        "citation": citation,
        "notes": None,
    }


# Verbatim fixture lines (reply_pdf_dump.txt) with their 1-based page anchors.
_P1_L8 = "01.01.03.01.01  Aushub Maschinell             250,000   m3   8,50      2.125,00"
_P1_L9 = "01.01.03.01.02  Sonderbodensondierung         10,000    m2   15,20     152,00"
_P1_L10 = "01.01.07.03.01  Stahlbeton C25/30             45,500    m3   185,00    8.417,50"
_P1_L11 = "01.01.07.03.02  Betonpumpenzuschlag           45,500    m3   12,50     568,75"


def _proposal(*, lines=None, unmapped=None) -> dict:
    return {
        "schema_version": "1.0",
        "token": TOKEN,
        "source_document_id": PDF_SRC,
        "source_format": "pdf",
        "quote": {
            "status": "received",
            "valid_until": "2027-09-30T00:00:00+00:00",
            "currency": "EUR",
            "nachlass_percent": None,
            # None disables the extractor's stated-total arithmetic check, so
            # a partial line set does not add an ungrounded mismatch field.
            "stated_total": None,
            "conditions": [],
            "decline_reason": None,
        },
        "lines": lines or [],
        "unmapped": unmapped or [],
    }


def _resolver(request: PriceRequest):
    return lambda rid: request if rid in (request.request_id, request.token) else None


def _lv_resolver():
    return lambda tender_id: POSITIONS


# ---------------------------------------------------------------------------
# 1. Full enqueue -> process -> persist cycle (real extractor)
# ---------------------------------------------------------------------------


def test_enqueue_process_persist_cycle() -> None:
    store = InMemoryJobStore()
    queue = JobQueue()
    sink = InMemoryQuoteSink()
    request = _request()

    # enqueue
    job = Job(
        kind="docling_ingest",
        payload={
            "tender_id": TENDER_ID,
            "text_export": REPLY_TXT,
            "request_id": request.request_id,
        },
    )
    store.create_job(job)
    queue.enqueue(job.job_id)

    # claim + run
    claimed = queue.claim(timeout=1.0)
    assert claimed == job.job_id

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
            _line(
                "p1-L9",
                _P1_L9,
                "01.01.03.01.02",
                "15.20",
                quantity="10.000",
                unit="m2",
                line_total="152.00",
                page=1,
                clause="L9",
            ),
        ]
    )
    result = docling_ingest(
        job.job_id,
        job.payload,
        model_call=_model_call(proposal),
        request_resolver=_resolver(request),
        quote_sink=sink,
        lv_positions=POSITIONS,
    )
    assert result["status"] == "succeeded"
    assert result["grounded_lines"] == 2
    assert result["ungrounded_lines"] == 0

    # persisted via the sink
    quote = sink.get(result["quote_id"])
    assert quote is not None
    assert quote.supplier_id == SUPPLIER_ID
    assert len(quote.grounded_lines) == 2


def test_grounding_preserved_citation_required() -> None:
    """A line without a citation must come out UNGROUNDED, never usable."""
    store = InMemoryJobStore()
    queue = JobQueue()
    sink = InMemoryQuoteSink()
    request = _request()

    job = Job(
        kind="docling_ingest",
        payload={
            "tender_id": TENDER_ID,
            "text_export": REPLY_TXT,
            "request_id": request.request_id,
        },
    )
    store.create_job(job)
    queue.enqueue(job.job_id)
    claimed = queue.claim(timeout=1.0)
    assert claimed == job.job_id

    # First line grounded (page+clause), second line deliberately missing citation.
    proposal = _proposal(
        lines=[
            _line("p1-L8", _P1_L8, "01.01.03.01.01", "8.50", page=1, clause="L8"),
            _line("p1-L11", _P1_L11, "01.01.07.03.02", "12.50", page=None, clause=None),
        ]
    )
    result = docling_ingest(
        job.job_id,
        job.payload,
        model_call=_model_call(proposal),
        request_resolver=_resolver(request),
        quote_sink=sink,
        lv_positions=POSITIONS,
    )
    assert result["status"] == "succeeded"
    assert result["grounded_lines"] == 1  # only the cited line is grounded
    assert result["ungrounded_lines"] >= 1  # the uncited line is kept, never dropped

    quote = sink.get(result["quote_id"])
    # Only grounded lines become QuoteLines; the citation-less line lives in
    # the ExtractionResult as an ungrounded row (never dropped, never coerced).
    assert len(quote.grounded_lines) == 1
    assert len(quote.lines) == 1


# ---------------------------------------------------------------------------
# 2. Docling-unavailable path
# ---------------------------------------------------------------------------


def test_docling_unavailable_blocks_job() -> None:
    request = _request()
    job = Job(
        kind="docling_ingest",
        payload={
            "tender_id": TENDER_ID,
            "raw_path": "/some/reply.pdf",
            "request_id": request.request_id,
        },
    )
    with pytest.raises(DoclingUnavailableError) as excinfo:
        docling_ingest(
            job.job_id,
            job.payload,
            model_call=_model_call(_proposal()),
            request_resolver=_resolver(request),
            quote_sink=InMemoryQuoteSink(),
            lv_positions=POSITIONS,
        )
    assert "docling_unavailable_on_worker" in str(excinfo.value)


def test_worker_marks_docling_job_blocked() -> None:
    """Through the worker's process_one: raw_path -> blocked state."""
    store = InMemoryJobStore()
    queue = JobQueue()
    sink = InMemoryQuoteSink()
    request = _request()

    job = Job(
        kind="docling_ingest",
        payload={"tender_id": TENDER_ID, "raw_path": "/x.pdf", "request_id": request.request_id},
    )
    store.create_job(job)
    queue.enqueue(job.job_id)

    worker = build_worker(
        store=store,
        queue=queue,
        quote_sink=sink,
        model_call=_model_call(_proposal()),
        request_resolver=_resolver(request),
        lv_position_resolver=_lv_resolver(),
    )
    final = worker.process_one(job.job_id)
    assert final is not None
    assert final.state == JobState.BLOCKED
    assert final.error == "docling_unavailable_on_worker"


def test_worker_successful_job_sets_succeeded() -> None:
    store = InMemoryJobStore()
    queue = JobQueue()
    sink = InMemoryQuoteSink()
    request = _request()

    job = Job(
        kind="docling_ingest",
        payload={
            "tender_id": TENDER_ID,
            "text_export": REPLY_TXT,
            "request_id": request.request_id,
        },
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
        quote_sink=sink,
        model_call=_model_call(proposal),
        request_resolver=_resolver(request),
        lv_position_resolver=_lv_resolver(),
    )
    final = worker.process_one(job.job_id)
    assert final.state == JobState.SUCCEEDED
    assert final.progress == 1.0
    result = json.loads(final.result)
    assert result["status"] == "succeeded"
    assert result["grounded_lines"] == 1


# ---------------------------------------------------------------------------
# 3. JsonFileJobStore survives a simulated restart
# ---------------------------------------------------------------------------


def test_json_file_store_survives_restart(tmp_path: Path) -> None:
    directory = tmp_path / "jobs"
    store = JsonFileJobStore(directory)
    job = Job(
        kind="docling_ingest",
        payload={"tender_id": TENDER_ID, "text_export": REPLY_TXT, "request_id": "req-9"},
    )
    store.create_job(job)
    job.state = JobState.RUNNING
    job.progress = 0.5
    store.update_job(job)

    # Simulated restart: a brand-new store instance over the same directory.
    store2 = JsonFileJobStore(directory)
    loaded = store2.get_job(job.job_id)
    assert loaded is not None
    assert loaded.kind == "docling_ingest"
    assert loaded.state == JobState.RUNNING
    assert loaded.progress == 0.5
    assert loaded.payload["request_id"] == "req-9"

    # Listing sees the durable job too.
    assert any(j.job_id == job.job_id for j in store2.list_jobs())


# ---------------------------------------------------------------------------
# 4. API router
# ---------------------------------------------------------------------------


def _router_app() -> FastAPI:
    store = InMemoryJobStore()
    queue = JobQueue()
    router = build_jobs_router(store=store, queue=queue)
    app = FastAPI()
    app.include_router(router)
    return app


def test_router_enqueue_returns_202_and_job_id() -> None:
    client = TestClient(_router_app())
    response = client.post(
        "/api/v1/tenders/tender-1/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
    )
    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "queued"
    assert body["job_id"].startswith("job_")


def test_router_enqueue_requires_content() -> None:
    client = TestClient(_router_app())
    response = client.post(
        "/api/v1/tenders/tender-1/replies",
        json={},
    )
    assert response.status_code == 422


def test_router_job_status_flow() -> None:
    store = InMemoryJobStore()
    queue = JobQueue()
    router = build_jobs_router(store=store, queue=queue)
    app = FastAPI()
    app.include_router(router)
    client = TestClient(app)

    response = client.post(
        "/api/v1/tenders/tender-1/replies",
        json={"text_export": REPLY_TXT, "request_id": "req-1"},
    )
    job_id = response.json()["job_id"]

    status = client.get(f"/api/v1/jobs/{job_id}")
    assert status.status_code == 200
    body = status.json()
    assert body["job_id"] == job_id
    assert body["kind"] == "docling_ingest"
    assert body["state"] == "queued"
    assert 0.0 <= body["progress"] <= 1.0

    # Unknown job -> 404.
    missing = client.get("/api/v1/jobs/job_nope")
    assert missing.status_code == 404
