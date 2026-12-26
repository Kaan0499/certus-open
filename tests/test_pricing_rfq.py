"""Pricing RFQ API tests (POST /api/v1/pricing/rfq, T04 draft reuse).

A flagged suggestion becomes a REAL PriceRequest DRAFT via the T04
constructor (``create_price_request``), persisted org-scoped on the pricing
RFQ pipeline's state_data so GET /api/v1/outreach lists it as "Entwurf".
HARD GATE under test: nothing is ever dispatched here (no outbox row, no
sent state) - sending stays in the existing outreach flow.
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from db.models import AuditLog, OutboxEntryRow, PipelineRun

ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

RFQ_BODY = {
    "position_text": "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
    "unit": "t",
    "gaeb_code": "01.01.001",
    "vetoes": ["k<3", "unit-mismatch"],
    "note": "Bitte Menge 120 t kalkulieren.",
}

SUPPLIER = {
    "name": "Belgor Bau GmbH",
    "email": "angebote@belgor-bau.example.com",
    "contact_person": "F. Belgor",
}


def _rfq(client, org_id: str, **overrides) -> dict:
    res = client.post(
        "/api/v1/pricing/rfq",
        headers={"X-Tenant-Id": org_id},
        json={**RFQ_BODY, **overrides},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _outreach(client, org_id: str) -> list[dict]:
    res = client.get("/api/v1/outreach", headers={"X-Tenant-Id": org_id})
    assert res.status_code == 200, res.text
    return res.json()["requests"]


# -- draft creation --------------------------------------------------------


def test_rfq_creates_unassigned_org_scoped_draft(make_app, db_session_factory) -> None:
    """(a) DRAFT request linked to the org, carrying hint + vetoes + note."""
    client = make_app()
    body = _rfq(client, ORG_A)
    assert body["request_id"].startswith("req_")
    assert body["state"] == "draft"
    assert body["supplier_id"] is None

    views = _outreach(client, ORG_A)
    assert len(views) == 1
    view = views[0]
    assert view["request_id"] == body["request_id"]
    assert view["status"] == "draft"
    assert view["sent_at"] is None
    assert view["due_at"] is not None
    assert "Bauschutt BM-1" in view["subject"]
    assert "unit-mismatch" in view["body_preview"]
    assert "Bitte Menge 120 t" in view["body_preview"]

    with db_session_factory() as session:
        row = session.scalar(select(PipelineRun).where(PipelineRun.org_id == uuid.UUID(ORG_A)))
        assert row is not None
        assert row.state_data["pipeline_id"] == "pricing-rfq"
        [req] = row.state_data["requests"]
        assert req["request_id"] == body["request_id"]
        assert req["status"] == "draft"
        assert req["supplier_id"] == "unassigned"
        assert req["disclosed_positions"] == []
        assert len(req["token"]) >= 32
        assert req["sent_at"] is None


def test_rfq_with_supplier_links_the_draft(make_app) -> None:
    """A known supplier_id pre-assigns the draft (org-scoped lookup)."""
    client = make_app()
    created = client.post("/api/v1/suppliers", headers={"X-Tenant-Id": ORG_A}, json=SUPPLIER)
    assert created.status_code == 201, created.text
    supplier_id = created.json()["supplier"]["supplier_id"]

    body = _rfq(client, ORG_A, supplier_id=supplier_id)
    assert body["supplier_id"] == supplier_id
    assert body["state"] == "draft"
    view = _outreach(client, ORG_A)[0]
    assert view["supplier_id"] == supplier_id
    assert view["status"] == "draft"


def test_rfq_drafts_accumulate_on_one_org_pipeline(make_app, db_session_factory) -> None:
    """A second RFQ appends to the SAME org pipeline (no row per request)."""
    client = make_app()
    first = _rfq(client, ORG_A)
    second = _rfq(client, ORG_A, gaeb_code="01.01.002", note=None)
    assert first["request_id"] != second["request_id"]

    with db_session_factory() as session:
        rows = session.scalars(
            select(PipelineRun).where(PipelineRun.org_id == uuid.UUID(ORG_A))
        ).all()
        assert len(rows) == 1
        assert [r["request_id"] for r in rows[0].state_data["requests"]] == [
            first["request_id"],
            second["request_id"],
        ]


# -- error mapping ---------------------------------------------------------


def test_rfq_unknown_supplier_is_404(make_app) -> None:
    """(b) An unknown supplier_id follows the suppliers-router 404 detail."""
    client = make_app()
    res = client.post(
        "/api/v1/pricing/rfq",
        headers={"X-Tenant-Id": ORG_A},
        json={**RFQ_BODY, "supplier_id": "sup_nope"},
    )
    assert res.status_code == 404
    assert "nicht gefunden" in res.json()["detail"]


def test_rfq_uncontactable_supplier_is_400(make_app) -> None:
    """A supplier without an email can never receive a request (T04 gate)."""
    client = make_app()
    created = client.post(
        "/api/v1/suppliers",
        headers={"X-Tenant-Id": ORG_A},
        json={"name": "Stiller Hof"},
    )
    assert created.status_code == 201, created.text
    supplier_id = created.json()["supplier"]["supplier_id"]
    res = client.post(
        "/api/v1/pricing/rfq",
        headers={"X-Tenant-Id": ORG_A},
        json={**RFQ_BODY, "supplier_id": supplier_id},
    )
    assert res.status_code == 400
    assert "not contactable" in res.json()["detail"]


# -- hard gate: no dispatch ------------------------------------------------


def test_rfq_never_dispatches(make_app, db_session_factory) -> None:
    """(c) No outbox row, no sent state - the draft is not dispatched."""
    client = make_app()
    _rfq(client, ORG_A, supplier_id=None)

    with db_session_factory() as session:
        assert session.scalars(select(OutboxEntryRow)).all() == []

    view = _outreach(client, ORG_A)[0]
    assert view["status"] == "draft"
    assert view["sent_at"] is None


def test_rfq_is_org_isolated(make_app) -> None:
    """Another org's outreach surface never sees the draft."""
    client = make_app()
    _rfq(client, ORG_A)
    assert _outreach(client, ORG_B) == []


# -- audit -----------------------------------------------------------------


def test_rfq_writes_worker_audit_row(make_app, db_session_factory) -> None:
    """(d) One audit row: role=worker, event=decision, position + vetoes."""
    client = make_app()
    _rfq(client, ORG_A)

    with db_session_factory() as session:
        rows = session.scalars(select(AuditLog).where(AuditLog.org_id == uuid.UUID(ORG_A))).all()
    assert len(rows) == 1
    row = rows[0]
    assert row.task_id == "pricing-engine"
    assert row.agent_id == "certus-pricing-api"
    assert row.role.value == "worker"
    assert row.event.value == "decision"
    assert "RFQ draft created from flagged suggestion" in row.summary
    assert RFQ_BODY["position_text"] in row.summary
    assert "k<3" in row.summary
