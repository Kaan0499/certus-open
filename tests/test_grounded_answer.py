"""Grounded supplier-question answer (P6): POST /api/v1/pricing/grounded-answer.

The "never guess, always cite" contract: a grounded answer cites the vault
record (source doc, price, unit, GAEB code); without a belegter Preis the
answer is the honest supplier-inquiry line — never a guess. Deterministic
(no LLM), org-scoped, market-aware (P1b).
"""

from __future__ import annotations

import uuid as _uuid

import pytest

from domains.construction.domain_knowledge import seed as seed_classes

ORG_A = "11111111-1111-4111-8111-111111111111"
ORG_DE = "22222222-2222-4222-8222-222222222222"
ORG_AT = "33333333-3333-4333-8333-333333333333"

TENDER_DATE = "2026-06-01"


@pytest.fixture(autouse=True)
def _fresh_agent_state():
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


def _seed(db_session) -> None:
    seed_classes(db_session)
    db_session.commit()


def _market_org(db_session, org_id: str, market: str) -> None:
    from db.models import Organization

    oid = _uuid.UUID(org_id)
    if db_session.get(Organization, oid) is None:
        db_session.add(
            Organization(
                id=oid, name=f"{market.upper()} Org", slug=f"{market}-{org_id[:8]}", market=market
            )
        )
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


def _ingest(client, org_id: str, positions: list[dict]) -> None:
    res = client.post(
        "/api/v1/vault/ingest", headers={"X-Tenant-Id": org_id}, json={"positions": positions}
    )
    assert res.status_code == 200, res.text


def _ask(client, org_id: str, position_text: str, question: str) -> dict:
    res = client.post(
        "/api/v1/pricing/grounded-answer",
        headers={"X-Tenant-Id": org_id},
        json={
            "position_text": position_text,
            "question": question,
            "tender_date": TENDER_DATE,
        },
    )
    assert res.status_code == 200, res.text
    return res.json()


def test_grounded_answer_cites_vault_record(make_app, db_session) -> None:
    """Belegter Preis: the answer cites the vault record, never guesses."""
    client = make_app()
    _seed(db_session)
    _market_org(db_session, ORG_DE, "de")
    _ingest(
        client,
        ORG_DE,
        [
            _position(
                "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001", price="80"
            ),
            _position(
                "Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002", price="85"
            ),
            _position("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003", price="90"),
        ],
    )
    body = _ask(
        client,
        ORG_DE,
        "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        "Gibt es einen belegten Preis für die Position?",
    )
    assert body["grounded"] is True
    assert body["market"] == "de"
    assert body["confidence"] > 0
    assert body["answer"].startswith("Belegter Preis aus api-ingest")
    citation = body["citation"]
    assert citation is not None
    assert citation["gaeb_code"] == "01.01.001"
    assert citation["unit"] == "t"
    # the cited price is the record's BPI-valorized price (80 on 2025-03-10)
    assert citation["price"] == "84.3401"
    assert citation["date"] == "2025-03-10"
    assert citation["record_id"]
    assert body["class"] == {
        "system": "EBV",
        "code": "BM-1",
        "label": "Bauschutt Recycling-Baustoff",
    }


def test_grounded_answer_without_match_is_honest(make_app, db_session) -> None:
    """Kein belegter Preis: the honest inquiry line — never a guess."""
    client = make_app()
    _seed(db_session)
    _market_org(db_session, ORG_DE, "de")
    _ingest(
        client,
        ORG_DE,
        [
            _position(
                "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001", price="80"
            )
        ],
    )
    body = _ask(
        client,
        ORG_DE,
        "Asphaltdeckschicht AC 11 einbauen inkl. Verdichten",
        "Was kostet die Asphaltdeckschicht?",
    )
    assert body["grounded"] is False
    assert body["citation"] is None
    assert body["confidence"] == 0.0
    assert body["answer"] == (
        "Kein belegter Vergleichspreis im Vault — Anfrage an Lieferanten statt Schätzung."
    )


def test_grounded_answer_market_switch_de_vs_at(make_app, db_session) -> None:
    """Same position, two markets: de resolves the EBV class, at stays flagged."""
    client = make_app()
    _seed(db_session)
    _market_org(db_session, ORG_DE, "de")
    _market_org(db_session, ORG_AT, "at")
    positions = [
        _position(
            "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001", price="80"
        )
    ]
    _ingest(client, ORG_DE, positions)
    _ingest(client, ORG_AT, positions)
    de = _ask(client, ORG_DE, "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", "Preis?")
    at = _ask(client, ORG_AT, "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", "Preis?")
    assert de["market"] == "de"
    assert at["market"] == "at"
    # identical vaults -> identical grounding AND citation, market only moves class
    assert de["grounded"] is True
    assert at["grounded"] is True
    assert {k: v for k, v in at["citation"].items() if k != "record_id"} == {
        k: v for k, v in de["citation"].items() if k != "record_id"
    }
    assert de["class"] is not None and de["class"]["system"] == "EBV"
    assert at["class"] is None  # OEBRV rows only: never guess a German class


def test_grounded_answer_validates_body(make_app) -> None:
    """Missing question / empty position_text => 422 (never a silent answer)."""
    client = make_app()
    res = client.post(
        "/api/v1/pricing/grounded-answer",
        headers={"X-Tenant-Id": ORG_A},
        json={"position_text": "Bauschutt BM-1 abfahren"},
    )
    assert res.status_code == 422
    res = client.post(
        "/api/v1/pricing/grounded-answer",
        headers={"X-Tenant-Id": ORG_A},
        json={"position_text": "", "question": "Preis?"},
    )
    assert res.status_code == 422
