"""Audit-trail export + usage metering endpoints (org-scoped)."""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, datetime, timedelta

import db.models  # noqa: F401
from db.models import (
    AuditLog,
    Organization,
    PipelineRun,
    Supplier,
    SupplierQuote,
    Tender,
)
from tests.test_analytics_api import _make_client


def _seed(session) -> str:
    org = Organization(id=uuid.uuid4(), name="Biz GmbH", slug=f"biz-{uuid.uuid4().hex[:8]}")
    session.add(org)
    session.flush()
    oid = org.id
    tender_id, run_id, pr_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    supplier_id = f"sup_{uuid.uuid4().hex[:8]}"
    session.add(Supplier(id=supplier_id, org_id=oid, name="Biz Bau", trades=[]))
    tender = Tender(id=tender_id, org_id=oid, title="T", source_file_sha="b" * 64, parsed_data={})
    run = PipelineRun(
        id=run_id,
        org_id=oid,
        tender_id=tender_id,
        stage="created",
        state_data={"pipeline_id": "pipe_biz"},
    )
    from db.models import PriceRequest

    pr = PriceRequest(
        id=pr_id, org_id=oid, pipeline_id=run_id, supplier_id=supplier_id, token="tok_biz"
    )
    quote = SupplierQuote(
        org_id=oid,
        price_request_id=pr_id,
        supplier_id=supplier_id,
        items=[{"position_number": "01", "unit_price": 9.5}],
    )
    session.add_all([tender, run, pr])
    session.flush()
    session.add(quote)

    base = datetime.now(UTC)
    for i, event in enumerate(("started", "review_passed", "blocked")):
        session.add(
            AuditLog(
                org_id=oid,
                task_id="T10",
                agent_id="biz",
                model="m",
                role="worker",
                event=event,
                summary=f"event {i}",
                created_at=base + timedelta(minutes=i),
            )
        )
    session.commit()
    return str(oid)


def test_audit_export_json_complete_order(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    client = _make_client(db_session_factory, sync_auth_sf(tmp_path))
    r = client.get("/api/v1/audit/export", headers={"X-Org-Id": org})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["count"] == 3
    stamps = [e["created_at"] for e in body["entries"]]
    assert stamps == sorted(stamps)
    entry = body["entries"][0]
    assert {"id", "task_id", "agent_id", "role", "event", "summary"} <= set(entry)


def test_audit_export_csv(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    client = _make_client(db_session_factory, sync_auth_sf(tmp_path))
    r = client.get("/api/v1/audit/export?format=csv", headers={"X-Org-Id": org})
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert len(rows) == 3
    assert rows[0]["event"] == "started"


def test_usage_counters(db_session, db_session_factory, tmp_path):
    org = _seed(db_session)
    client = _make_client(db_session_factory, sync_auth_sf(tmp_path))
    r = client.get("/api/v1/usage", headers={"X-Org-Id": org})
    assert r.status_code == 200, r.text
    u = r.json()
    assert u["tenders"] == 1
    assert u["pipeline_runs"] == 1
    assert u["quotes_received"] == 1
    assert u["priced_lines"] == 1
    assert u["audit_events"] == 3


def test_usage_isolated_for_stranger_org(db_session, db_session_factory, tmp_path):
    _seed(db_session)
    stranger = str(uuid.uuid4())
    client = _make_client(db_session_factory, sync_auth_sf(tmp_path))
    r = client.get("/api/v1/usage", headers={"X-Org-Id": stranger})
    u = r.json()
    assert (u["tenders"], u["pipeline_runs"], u["quotes_received"]) == (0, 0, 0)


def sync_auth_sf(tmp_path):
    from tests.conftest import sync_auth_session_factory

    return sync_auth_session_factory(tmp_path)
