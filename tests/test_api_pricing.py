"""Pricing engine API tests.

The full wire surface over the real DB-backed app (``make_app`` fixture):
classes, vault list, ingest, suggest (manual / supplier_rfq / prefill_confirm),
confirm, correct + org isolation via the ``X-Tenant-Id`` header. Prices are
asserted as contract strings ("80", "85", "92" - never "80.0000").
"""

from __future__ import annotations

import uuid as _uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from domains.construction.domain_knowledge import seed as seed_classes

#: Fixed, distinct tenant ids (unique per test so the module-level suggestion
#: cache never leaks across cases).
ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ORG_C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ORG_D = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"

TENDER_DATE = "2026-06-01"


@pytest.fixture(autouse=True)
def _fresh_agent_state():
    """The suggestion cache is module-level: isolate."""
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


def _seed(db_session) -> None:
    """Persist the curated EBV/OEBRV class tables (classify reads them)."""
    seed_classes(db_session)
    db_session.commit()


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


def _bm1_positions() -> list[dict]:
    """The 3 comparable Bauschutt BM-1 records (min-k=3 satisfiable)."""
    return [
        _position(
            "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001", price="80"
        ),
        _position("Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002", price="85"),
        _position("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003", price="90"),
    ]


def _ingest(client, org_id: str, positions: list[dict]) -> None:
    res = client.post(
        "/api/v1/vault/ingest", headers={"X-Tenant-Id": org_id}, json={"positions": positions}
    )
    assert res.status_code == 200, res.text


def _de_market_org(db_session, org_id: str) -> None:
    """Create the tenant as a market="de" org (P1b).

    The demo positions classify into the GERMAN EBV class set (Bauschutt
    BM-1) — an org on the default "at" market resolves only OEBRV rows, so
    the German-corpus suggest tests run against a de-market org.
    """
    from db.models import Organization

    oid = _uuid.UUID(org_id)
    if db_session.get(Organization, oid) is None:
        db_session.add(Organization(id=oid, name="DE Org", slug=f"de-{org_id[:8]}", market="de"))
        db_session.commit()


def _first_record_id(client, org_id: str) -> str:
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": org_id})
    assert res.status_code == 200, res.text
    return res.json()["records"][0]["id"]


# -- classes -------------------------------------------------------------------


def test_classes_endpoint_returns_curated_ebv_classes(make_app, db_session) -> None:
    """GET /pricing/classes - the curated EBV classes + regulations (global)."""
    client = make_app()
    _seed(db_session)
    res = client.get("/api/v1/pricing/classes")
    assert res.status_code == 200, res.text
    payload = res.json()
    codes = {c["code"] for c in payload["classes"]}
    assert "BM-1" in codes
    assert "BM-0" in codes
    bm1 = next(c for c in payload["classes"] if c["code"] == "BM-1")
    assert bm1["system"] == "EBV"
    assert bm1["effective_from"] == "2023-08-01"
    assert bm1["obsolete_from"] is None
    refs = {(r["system"], r["ref"]) for r in payload["regulations"]}
    assert ("EBV", "EBV-2023") in refs
    # cost_ranges: the curated gate-fee reference data (KB §5.1) is exposed
    ranges = payload["cost_ranges"]
    assert len(ranges) >= 13
    bauschutt = next(r for r in ranges if r["material"].startswith("Bauschutt"))
    assert bauschutt["eur_per_tonne_min"] == 40.0
    assert bauschutt["eur_per_tonne_max"] == 60.0
    assert "BM-1" in bauschutt["classes"]
    assert bauschutt["confidence"] == "HIGH"


def test_ingest_source_doc_labels_provenance(make_app) -> None:
    """The optional source_doc labels the batch's provenance document (demo)."""
    client = make_app()
    res = client.post(
        "/api/v1/vault/ingest",
        headers={"X-Tenant-Id": ORG_A},
        json={
            "source_doc": "demo-lv-2025.xlsx",
            "positions": [
                {"position_text": "Bauschutt BM-1 abfahren", "unit": "t", "price_raw": "45"}
            ],
        },
    )
    assert res.status_code == 200, res.text
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_A})
    rec = res.json()["records"][0]
    assert rec["provenance"]["doc"] == "demo-lv-2025.xlsx"
    # default stays "api-ingest"
    _ingest(client, ORG_A, [_position("Bauschutt BM-1 Container", code="01.01.002", price="85")])
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_A})
    other = next(r for r in res.json()["records"] if r["gaeb_code"] == "01.01.002")
    assert other["provenance"]["doc"] == "api-ingest"


# -- vault ---------------------------------------------------------------------


def test_ingest_then_vault_lists(make_app) -> None:
    """POST /vault/ingest -> GET /vault shows the records, contract shape."""
    client = make_app()
    _ingest(
        client,
        ORG_A,
        [
            _position("Bauschutt BM-1 abfahren", code="01.01.001", price="80"),
            _position("Bauschutt BM-1 Container 7m³", code="01.01.002", price="85"),
        ],
    )
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_A})
    assert res.status_code == 200, res.text
    records = res.json()["records"]
    assert len(records) == 2
    rec = next(r for r in records if r["gaeb_code"] == "01.01.001")
    assert rec["position_text"] == "Bauschutt BM-1 abfahren"
    assert rec["unit"] == "t"
    assert rec["price_raw"] == "80"
    # BPI valorized (official chained series, 2020=100): 2025-03-10 -> 2025Q1
    # (123.5) to today -> holds at 2026Q2 (130.2): 80 * 130.2/123.5 = 84.3401
    assert rec["price_valorized"] == "84.3401"
    assert rec["date"] == "2025-03-10"
    assert rec["supplier"] == "Abbruch AG"
    assert rec["project"] is None
    assert rec["provenance"]["source"] == "api"
    assert rec["provenance"]["doc"] == "api-ingest"
    assert "valorized:bpi-2026q2" in rec["quality"]


def test_ingest_reports_duplicate_positions(make_app) -> None:
    """Two identical batch rows are deduped by the D3 pipeline."""
    client = make_app()
    dup = _position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")
    res = client.post(
        "/api/v1/vault/ingest",
        headers={"X-Tenant-Id": ORG_A},
        json={"positions": [dup, dup]},
    )
    assert res.status_code == 200, res.text
    assert res.json() == {"ingested": 1}


# -- suggest -------------------------------------------------------------------


def test_suggest_empty_vault_manual(make_app, db_session) -> None:
    """Cold start (D9): no vault context => flagged => manual."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_A)
    res = client.post(
        "/api/v1/pricing/suggest",
        headers={"X-Tenant-Id": ORG_A},
        json={
            "positions": [{"position_text": "Bauschutt BM-1 abfahren", "unit": "t"}],
            "tender_date": TENDER_DATE,
        },
    )
    assert res.status_code == 200, res.text
    [s] = res.json()["suggestions"]
    assert s["mode"] == "flagged"
    assert s["action"] == "manual"
    assert s["price"] is None
    assert s["citation"] is None
    assert any(v.startswith("k<") for v in s["vetoes"])
    assert s["class"] == "BM-1"
    assert s["class_conf"] == 0.99


def test_suggest_min_k_scenario_supplier_rfq(make_app, db_session) -> None:
    """Only 2 usable candidates => k<3 veto => flagged with context => RFQ."""
    client = make_app()
    _seed(db_session)
    _ingest(client, ORG_D, _bm1_positions()[:2])
    res = client.post(
        "/api/v1/pricing/suggest",
        headers={"X-Tenant-Id": ORG_D},
        json={
            "positions": [
                {
                    "position_text": "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
                    "gaeb_code": "01.01.001",
                    "unit": "t",
                }
            ],
            "tender_date": TENDER_DATE,
        },
    )
    assert res.status_code == 200, res.text
    [s] = res.json()["suggestions"]
    assert s["mode"] == "flagged"
    assert s["action"] == "supplier_rfq"
    assert s["price"] is None
    assert any(v.startswith("k<") for v in s["vetoes"])
    assert s["citation"] is not None  # context to ask about


def test_suggest_seeded_vault_prefill_confirm(make_app, db_session) -> None:
    """Min-k met + exact GAEB fast path => prefill_confirm with citation."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_B)
    _ingest(client, ORG_B, _bm1_positions())
    res = client.post(
        "/api/v1/pricing/suggest",
        headers={"X-Tenant-Id": ORG_B},
        json={
            "positions": [
                {
                    "position_text": "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
                    "gaeb_code": "01.01.001",
                    "unit": "t",
                }
            ],
            "tender_date": TENDER_DATE,
        },
    )
    assert res.status_code == 200, res.text
    [s] = res.json()["suggestions"]
    assert s["action"] == "prefill_confirm"
    assert s["action_reason"] == "initial-confirm-1-of-5"
    assert s["mode"] == "fast_path"
    # the cited record's BPI-valorized price (80 raw on 2025-03-10 -> 84.3401)
    assert s["price"] == "84.3401"
    assert s["class"] == "BM-1"
    assert s["class_conf"] == 0.99
    citation = s["citation"]
    assert citation is not None
    assert citation["gaeb_code"] == "01.01.001"
    assert citation["unit"] == "t"
    assert citation["provenance"]["source"] == "api"
    assert citation["record_id"]


# -- confirm / correct ---------------------------------------------------------


def test_confirm_writes_user_confirmed_feedback(make_app, db_session) -> None:
    """Accept a suggested price: feedback row + quality tag on the record."""
    client = make_app()
    _ingest(client, ORG_C, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_C)
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_C},
        json={"record_id": record_id, "price": "85", "note": "bestätigt"},
    )
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["ok"] is True
    assert body["feedback_id"]

    records = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_C}).json()["records"]
    assert "user-confirmed" in records[0]["quality"]

    from db.models.vault import VaultFeedback

    row = db_session.scalar(select(VaultFeedback))
    assert row is not None
    assert row.action == "accepted"
    assert row.provenance == "user-confirmed"
    # price_before = the record's BPI-valorized price at confirm time
    assert row.price_before == Decimal("84.3401")
    assert row.price_after == Decimal(85)
    assert row.note == "bestätigt"
    assert str(row.id) == body["feedback_id"]


def test_correct_updates_valorized_price_and_creates_feedback(make_app, db_session) -> None:
    """Correct a price: price_valorized re-valorized, raw price untouched."""
    client = make_app()
    _ingest(client, ORG_D, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_D)
    res = client.post(
        "/api/v1/pricing/correct",
        headers={"X-Tenant-Id": ORG_D},
        json={"record_id": record_id, "corrected_price": "92", "note": "Nachkalkulation"},
    )
    assert res.status_code == 200, res.text
    assert res.json()["ok"] is True

    [rec] = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_D}).json()["records"]
    # corrected 92 re-valorized from 2025-03-10 (2025Q1 = 123.5) to today
    # (holds 2026Q2 = 130.2): 92 * 130.2/123.5 = 96.9911
    assert rec["price_valorized"] == "96.9911"
    assert rec["price_raw"] == "80"
    assert "user-confirmed" in rec["quality"]

    from db.models.vault import VaultFeedback

    row = db_session.scalar(select(VaultFeedback))
    assert row is not None
    assert row.action == "corrected"
    # price_before = the record's BPI-valorized price at correction time
    assert row.price_before == Decimal("84.3401")
    assert row.price_after == Decimal(92)
    assert row.note == "Nachkalkulation"


def test_confirm_unknown_record_is_400(make_app) -> None:
    """A record that is not in the acting org => 400 (never a silent no-op)."""
    client = make_app()
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": str(_uuid.uuid4()), "price": "85"},
    )
    assert res.status_code == 400
    res = client.post(
        "/api/v1/pricing/correct",
        headers={"X-Tenant-Id": ORG_A},
        json={"record_id": str(_uuid.uuid4()), "corrected_price": "92"},
    )
    assert res.status_code == 400


# -- org isolation -------------------------------------------------------------


def test_org_isolation_vault_and_feedback(make_app) -> None:
    """X-Tenant-Id: A's vault is invisible to B, and vice versa."""
    client = make_app()
    _ingest(client, ORG_A, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    _ingest(
        client,
        ORG_B,
        [_position("Ausbau Asphalt Recycling-Baustoff BM-2 fraesen", code="02.02.001", price="30")],
    )

    a_records = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_A}).json()["records"]
    b_records = client.get("/api/v1/vault", headers={"X-Tenant-Id": ORG_B}).json()["records"]
    assert [r["position_text"] for r in a_records] == ["Bauschutt BM-1 abfahren"]
    assert [r["position_text"] for r in b_records] == [
        "Ausbau Asphalt Recycling-Baustoff BM-2 fraesen"
    ]

    # Cross-org feedback is a 400 (write path enforces the boundary too).
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_B},
        json={"record_id": a_records[0]["id"], "price": "85"},
    )
    assert res.status_code == 400
