"""Analytics endpoints: pricing history, supplier performance, compliance.

Seeds one org with two suppliers, a sent/answered/on-time request mix and two
quotes with unit prices, then asserts the JSON shapes, the derived rates and
the CSV export columns. Isolation: every case runs against truncated tables
(``db_isolation`` via ``db_session``) and reads through the acting-org header,
so cross-tenant numbers must never leak.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC

import db.models  # noqa: F401
from db.models import AuditLog, Organization, PriceRequest, Supplier, SupplierQuote
from tests.conftest import sync_auth_session_factory

ORG = None  # resolved in fixture


def _make_client(db_session_factory, sync_sf):
    import sys as _sys

    from fastapi.testclient import TestClient as _TC

    _sys.path.insert(0, ".")

    from app.api import create_app
    from tests.test_t10_orchestrator import (
        fake_rulebook_factory,
        prompt_driven_model_call,
    )

    return _TC(
        create_app(
            model_call=prompt_driven_model_call,
            rulebook_call=fake_rulebook_factory(True),
            ledger_path=None or __import__("pathlib").Path(".tmp_backup") / "an.jsonl",
            session_factory=db_session_factory,
            auth_session_factory=sync_sf,
        )
    )


def _seed(session) -> str:
    """One org, two suppliers, requests (sent/answered/on-time), quotes."""
    from db.models import PipelineRun, Tender

    org = Organization(id=uuid.uuid4(), name="Analytics GmbH", slug=f"an-{uuid.uuid4().hex[:8]}")
    session.add(org)
    session.flush()
    oid = org.id

    tender = Tender(
        id=uuid.uuid4(), org_id=oid, title="Analytics LV", source_file_sha="a" * 64, parsed_data={}
    )
    run = PipelineRun(
        org_id=oid,
        tender_id=tender.id,
        stage="created",
        state_data={"pipeline_id": "pipe_analytics"},
    )
    session.add_all([tender, run])
    session.flush()
    pipe_id = run.id

    s_fast = Supplier(
        id=f"sup_{uuid.uuid4().hex[:10]}",
        org_id=oid,
        name="Alpha Bau",
        contact_email="alpha@x.example.com",
        trades=["hochbau"],
    )
    s_slow = Supplier(
        id=f"sup_{uuid.uuid4().hex[:10]}",
        org_id=oid,
        name="Beta Trockenbau",
        contact_email="beta@x.example.com",
        trades=["trockenbau"],
    )
    session.add_all([s_fast, s_slow])
    session.flush()

    from datetime import datetime, timedelta

    now = datetime.now(UTC)

    # Alpha: asked once, answered on time, quoted with 2 priced lines
    rid1, rid2 = uuid.uuid4(), uuid.uuid4()
    r1 = PriceRequest(
        id=rid1,
        org_id=oid,
        pipeline_id=pipe_id,
        supplier_id=s_fast.id,
        token="tok_alpha",
        status="responded",
        sent_at=now - timedelta(days=3),
        responded_at=now - timedelta(days=2),
        due_at=now - timedelta(days=1),
    )
    q1 = SupplierQuote(
        org_id=oid,
        price_request_id=rid1,
        supplier_id=s_fast.id,
        items=[
            {"position_number": "01", "unit_price": 100.0},
            {"position_number": "02", "unit_price": 50.0},
        ],
    )
    # Beta: asked once, answered LATE, quoted higher
    r2 = PriceRequest(
        id=rid2,
        org_id=oid,
        pipeline_id=pipe_id,
        supplier_id=s_slow.id,
        token="tok_beta",
        status="responded",
        sent_at=now - timedelta(days=3),
        responded_at=now - timedelta(hours=6),
        due_at=now - timedelta(days=1),
    )
    q2 = SupplierQuote(
        org_id=oid,
        price_request_id=rid2,
        supplier_id=s_slow.id,
        items=[{"position_number": "01", "unit_price": 140.0}],
    )
    session.add_all([r1, r2])
    session.flush()  # materialise request ids so quote FKs bind
    session.add_all([q1, q2])

    session.add_all(
        [
            AuditLog(
                org_id=oid,
                task_id="T07",
                agent_id="a",
                model="m",
                role="reviewer",
                event="review_passed",
                summary="ok",
            ),
            AuditLog(
                org_id=oid,
                task_id="T07",
                agent_id="a",
                model="m",
                role="reviewer",
                event="review_failed",
                summary="KO Z00.1",
            ),
            AuditLog(
                org_id=oid,
                task_id="T09",
                agent_id="a",
                model="m",
                role="worker",
                event="blocked",
                summary="export blocked",
            ),
        ]
    )
    session.commit()
    return str(oid)


def test_pricing_history_json_and_csv(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    sync_sf = sync_auth_session_factory(tmp_path)
    client = _make_client(db_session_factory, sync_sf)
    r = client.get("/api/v1/analytics/pricing-history", headers={"X-Org-Id": org})
    assert r.status_code == 200, r.text
    points = r.json()["points"]
    assert len(points) == 2
    alpha = next(p for p in points if p["supplier_name"] == "Alpha Bau")
    assert alpha["avg_unit_price"] == 75.0
    assert alpha["min_unit_price"] == 50.0 and alpha["max_unit_price"] == 100.0
    assert alpha["line_count"] == 2

    rcsv = client.get("/api/v1/analytics/pricing-history?format=csv", headers={"X-Org-Id": org})
    assert rcsv.status_code == 200
    assert rcsv.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(rcsv.text)))
    assert {row["supplier_name"] for row in rows} == {"Alpha Bau", "Beta Trockenbau"}
    assert list(rows[0].keys())[:3] == ["date", "supplier_name", "status"]


def test_supplier_performance_rates_and_csv(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    sync_sf = sync_auth_session_factory(tmp_path)
    client = _make_client(db_session_factory, sync_sf)
    r = client.get("/api/v1/analytics/supplier-performance", headers={"X-Org-Id": org})
    assert r.status_code == 200, r.text
    rows = {s["name"]: s for s in r.json()["suppliers"]}
    alpha = rows["Alpha Bau"]
    beta = rows["Beta Trockenbau"]
    assert alpha["requests_sent"] == 1 and alpha["responses_received"] == 1
    assert alpha["response_rate"] == 1.0
    assert alpha["on_time_rate"] == 1.0
    assert alpha["avg_unit_price"] == 75.0
    assert beta["on_time_rate"] == 0.0  # answered 5 days late
    # reliability blends response (w1) + on-time (w0.5): beta => (1*1 + 0*0.5)/1.5
    assert abs(beta["reliability_score"] - round(2 / 3, 4)) < 1e-6

    rcsv = client.get(
        "/api/v1/analytics/supplier-performance?format=csv", headers={"X-Org-Id": org}
    )
    rows_csv = list(csv.DictReader(io.StringIO(rcsv.text)))
    assert "reliability_score" in rows_csv[0]


def test_compliance_outcomes_totals_and_pass_rate(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    sync_sf = sync_auth_session_factory(tmp_path)
    client = _make_client(db_session_factory, sync_sf)
    r = client.get("/api/v1/analytics/compliance-outcomes", headers={"X-Org-Id": org})
    assert r.status_code == 200, r.text
    body = r.json()
    totals = body["totals"]
    assert totals["review_passed"] == 1
    assert totals["review_failed"] == 1
    assert totals["blocked"] == 1
    assert body["review_pass_rate"] == 0.5
    assert body["blocked_events"] >= 2
    assert any("KO" in f["summary"] for f in body["recent_failures"])

    rcsv = client.get("/api/v1/analytics/compliance-outcomes?format=csv", headers={"X-Org-Id": org})
    rows = list(csv.DictReader(io.StringIO(rcsv.text)))
    assert rows and "date" in rows[0]


def test_tenant_isolation_no_cross_org_leak(db_session, db_session_factory, tmp_path):
    _org_a = _seed(db_session)
    stranger = str(uuid.uuid4())
    sync_sf = sync_auth_session_factory(tmp_path)
    client = _make_client(db_session_factory, sync_sf)
    r = client.get("/api/v1/analytics/pricing-history", headers={"X-Org-Id": stranger})
    assert r.status_code == 200
    assert r.json()["points"] == []
