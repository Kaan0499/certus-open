"""Audit-ledger tests for the pricing confirm/correct endpoints (role=human).

POST /api/v1/pricing/confirm writes a ``decision`` audit row, POST
/api/v1/pricing/correct a ``human_override`` row â€” org-scoped, with the
confirmed/corrected prices in the summary. A failed confirm (foreign record
-> 400) writes no audit row at all.
"""

from __future__ import annotations

import uuid as _uuid
from decimal import Decimal

from sqlalchemy import select

from db.models import AuditLog
from db.models.vault import VaultFeedback

ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


def _position(text: str, *, code: str, price: str) -> dict:
    return {
        "position_text": text,
        "gaeb_code": code,
        "unit": "t",
        "price_raw": price,
        "date": "2025-03-10",
        "supplier": "Abbruch AG",
        "project": None,
    }


def _ingest(client, org_id: str, positions: list[dict]) -> None:
    res = client.post(
        "/api/v1/vault/ingest", headers={"X-Tenant-Id": org_id}, json={"positions": positions}
    )
    assert res.status_code == 200, res.text


def _first_record_id(client, org_id: str) -> str:
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": org_id})
    assert res.status_code == 200, res.text
    return res.json()["records"][0]["id"]


def _audit_rows(db_session) -> list[AuditLog]:
    return list(db_session.scalars(select(AuditLog)).all())


def _pricing_audit_rows(db_session) -> list[AuditLog]:
    """Pricing-engine rows only: vault-ingest audits as PROGRESS now (5.1),
    so confirm/correct assertions scope by task_id."""
    return [r for r in _audit_rows(db_session) if r.task_id == "pricing-engine"]


def test_confirm_writes_human_decision_audit_row(make_app, db_session) -> None:
    """(a) confirm: audit_log row role=human, event=decision, record id in summary."""
    client = make_app()
    _ingest(client, ORG_A, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_A)
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": record_id, "price": "85"},
    )
    assert res.status_code == 200, res.text
    [row] = _pricing_audit_rows(db_session)
    assert row.role.value == "human"
    assert row.event.value == "decision"
    assert row.task_id == "pricing-engine"
    assert row.agent_id == "certus-pricing-api"
    assert record_id in row.summary
    assert "accepted" in row.summary
    assert "at price 85" in row.summary
    assert "Bauschutt BM-1 abfahren" in row.summary


def test_correct_writes_human_override_audit_row(make_app, db_session) -> None:
    """(b) correct: role=human + human_override event, both prices in summary."""
    client = make_app()
    _ingest(client, ORG_A, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_A)
    res = client.post(
        "/api/v1/pricing/correct",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": record_id, "corrected_price": "92", "note": "Nachkalkulation"},
    )
    assert res.status_code == 200, res.text
    [row] = _pricing_audit_rows(db_session)
    assert row.role.value == "human"
    assert row.event.value == "human_override"
    assert record_id in row.summary
    # The correction trail reports the record's effective (valorized) price
    # before the human override — with the real BpiIndex the ingest no longer
    # leaves price_valorized == price_raw, so derive the expectation from the
    # feedback row's price_before.
    feedback = db_session.scalars(
        select(VaultFeedback).where(VaultFeedback.vault_record_id == _uuid.UUID(record_id))
    ).one()
    assert feedback.price_before is not None
    assert f"from price {feedback.price_before.quantize(Decimal('0.0001'))} to 92" in row.summary
    assert "corrected" in row.summary
    assert "Nachkalkulation" in row.summary


def test_failed_confirm_writes_no_audit_row(make_app, db_session) -> None:
    """(c) a foreign record_id is a 400 and leaves the ledger untouched."""
    client = make_app()
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": str(_uuid.uuid4()), "price": "85"},
    )
    assert res.status_code == 400
    assert _audit_rows(db_session) == []


def test_audit_row_carries_org_id(make_app, db_session) -> None:
    """(d) the audit row is org-scoped to the acting tenant."""
    client = make_app()
    _ingest(client, ORG_A, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_A)
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": record_id, "price": "85"},
    )
    assert res.status_code == 200, res.text
    [row] = _pricing_audit_rows(db_session)
    assert str(row.org_id) == ORG_A
