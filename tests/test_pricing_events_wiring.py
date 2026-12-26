"""D11 events wiring tests: the pricing endpoints leave a PricingEvent trail.

POST /api/v1/pricing/suggest records one ``suggestion`` event per routed
position (confidence, suggestion payload, vetoes, routing context); POST
/pricing/confirm records a paired ``accept`` event and POST /pricing/correct
a paired ``edit`` event — the pairing key is the vault record the suggestion
CITED (record_accept/record_edit carry the original confidence, D11).
Confirm idempotency mirrors the decision-audit gate exactly: a repeated
confirm (same record, price, note) never duplicates events, while a
changed price/note IS a new human decision and writes a new paired event
+ audit row. A record with no suggestion trail is still captured
(unpaired). With a real 30-accept trail the calibration report is a REAL
report (status ok), not insufficient_data.
"""

from __future__ import annotations

import uuid as _uuid
from decimal import Decimal

import pytest
from sqlalchemy import select

from db.models import AuditLog
from db.models.data_strategy_events import PricingEvent
from db.models.enums import PricingEventType
from db.models.vault import VaultFeedback
from domains.construction.domain_knowledge import seed as seed_classes

#: Fixed, distinct tenant ids (unique per test so the module-level suggestion
#: cache never leaks across cases).
ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
ORG_C = "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
ORG_D = "dddddddd-dddd-4ddd-8ddd-dddddddddddd"
ORG_E = "eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee"
ORG_F = "ffffffff-ffff-4fff-8fff-ffffffffffff"

TENDER_DATE = "2026-06-01"

#: calibration.MIN_SAMPLE_EVENTS — the honest sample bar for a real report.
MIN_SAMPLE_EVENTS = 30

BM1_TOP = "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren"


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
        _position(BM1_TOP, code="01.01.001", price="80"),
        _position("Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002", price="85"),
        _position("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003", price="90"),
    ]


def _ingest(client, org_id: str, positions: list[dict]) -> None:
    res = client.post(
        "/api/v1/vault/ingest", headers={"X-Tenant-Id": org_id}, json={"positions": positions}
    )
    assert res.status_code == 200, res.text


def _de_market_org(db_session, org_id: str) -> None:
    """Create the tenant as a market="de" org (the BM-1 corpus is German EBV)."""
    from db.models import Organization

    oid = _uuid.UUID(org_id)
    if db_session.get(Organization, oid) is None:
        db_session.add(Organization(id=oid, name="DE Org", slug=f"de-{org_id[:8]}", market="de"))
        db_session.commit()


def _suggest(client, org_id: str, positions: list[dict]) -> list[dict]:
    res = client.post(
        "/api/v1/pricing/suggest",
        headers={"X-Tenant-Id": org_id},
        json={"positions": positions, "tender_date": TENDER_DATE},
    )
    assert res.status_code == 200, res.text
    return res.json()["suggestions"]


def _events(db_session, event_type: PricingEventType) -> list[PricingEvent]:
    return list(
        db_session.scalars(
            select(PricingEvent).where(PricingEvent.event_type == event_type.value)
        ).all()
    )


def _first_record_id(client, org_id: str) -> str:
    res = client.get("/api/v1/vault", headers={"X-Tenant-Id": org_id})
    assert res.status_code == 200, res.text
    return res.json()["records"][0]["id"]


# -- suggest -------------------------------------------------------------------


def test_suggest_records_one_suggestion_event_per_position(make_app, db_session) -> None:
    """(a) suggest: one suggestion event per position — text, confidence,
    suggestion payload (price/mode/cache_key/citation), vetoes, routing."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_A)
    _ingest(client, ORG_A, _bm1_positions())
    # unit m2 vs vault unit t => the unit-mismatch hard veto fires with
    # candidate context (deterministic flagged scenario, D7).
    suggestions = _suggest(
        client,
        ORG_A,
        [
            {"position_text": BM1_TOP, "gaeb_code": "01.01.001", "unit": "t"},
            {
                "position_text": "Bauschutt BM-1 Container 7m³ liefern",
                "gaeb_code": None,
                "unit": "m2",
            },
        ],
    )
    assert len(suggestions) == 2
    [fast, flagged] = suggestions
    assert fast["mode"] == "fast_path" and fast["action"] == "prefill_confirm"
    assert flagged["mode"] == "flagged"

    events = _events(db_session, PricingEventType.SUGGESTION)
    assert len(events) == 2  # one per position, nothing more

    fast_ev = next(e for e in events if e.position_text == BM1_TOP)
    assert fast_ev.confidence == fast["confidence"]
    assert fast_ev.gaeb_code == "01.01.001"
    assert fast_ev.suggestion["mode"] == "fast_path"
    assert fast_ev.suggestion["price"] == fast["price"]  # "84.3401" (BPI-valorized)
    assert fast_ev.suggestion["cache_key"].startswith(f"{ORG_A}:")  # org-scoped D6 key
    assert fast_ev.suggestion["citation"]["record_id"] == fast["citation"]["record_id"]
    assert fast_ev.vetoes == []
    assert fast_ev.payload["action"] == "prefill_confirm"
    assert fast_ev.payload["action_reason"] == "initial-confirm-1-of-5"

    flagged_ev = next(
        e for e in events if e.position_text == "Bauschutt BM-1 Container 7m³ liefern"
    )
    assert flagged_ev.confidence == flagged["confidence"]
    assert flagged_ev.suggestion["mode"] == "flagged"
    assert flagged_ev.suggestion["price"] is None
    assert "unit-mismatch:m²!=t" in flagged_ev.vetoes
    assert flagged_ev.payload["action"] == "supplier_rfq"


# -- confirm -------------------------------------------------------------------


def test_confirm_records_paired_accept_event(make_app, db_session) -> None:
    """(b) confirm after suggest: ACCEPT event PAIRED with the cited
    suggestion event (original_event_id + original_confidence carried)."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_B)
    _ingest(client, ORG_B, _bm1_positions())
    [s] = _suggest(
        client, ORG_B, [{"position_text": BM1_TOP, "gaeb_code": "01.01.001", "unit": "t"}]
    )
    cited = s["citation"]["record_id"]
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_B},
        json={"record_id": cited, "price": "85", "note": "bestätigt"},
    )
    assert res.status_code == 200, res.text

    [original] = _events(db_session, PricingEventType.SUGGESTION)
    [accept] = _events(db_session, PricingEventType.ACCEPT)
    assert accept.original_event_id == original.id
    assert accept.original_confidence == original.confidence
    assert accept.position_text == original.position_text  # the TENDER position text
    assert accept.gaeb_code == original.gaeb_code
    assert accept.note == "bestätigt"
    assert accept.payload["vault_record_id"] == cited
    assert accept.payload["feedback_id"] == res.json()["feedback_id"]


def test_confirm_twice_writes_no_duplicate_events(make_app, db_session) -> None:
    """(c) idempotency: a repeated confirm (same record, price, note)
    writes ONE accept event — the same unchanged gate as the decision
    audit row. A re-confirm with a CHANGED price is a new human decision:
    it writes a NEW paired accept event + audit row (the gate compares
    against the persisted feedback snapshotted BEFORE the in-place
    write-back, not against what this request just wrote)."""
    client = make_app()
    _ingest(client, ORG_C, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_C)
    headers = {"X-Tenant-Id": ORG_C}
    body = {"record_id": record_id, "price": "85", "note": "bestätigt"}

    first = client.post("/api/v1/pricing/confirm", headers=headers, json=body)
    assert first.status_code == 200, first.text
    second = client.post("/api/v1/pricing/confirm", headers=headers, json=body)
    assert second.status_code == 200, second.text
    assert second.json()["feedback_id"] == first.json()["feedback_id"]

    accepts = _events(db_session, PricingEventType.ACCEPT)
    assert len(accepts) == 1
    audits = [
        row for row in db_session.scalars(select(AuditLog)).all() if row.task_id == "pricing-engine"
    ]
    assert len(audits) == 1

    # A re-confirm with a changed price is a NEW decision: a second paired
    # accept event and a second audit row, while the VaultFeedback row
    # itself is updated in place (unique (record, action) upsert).
    third = client.post(
        "/api/v1/pricing/confirm",
        headers=headers,
        json={"record_id": record_id, "price": "90", "note": "bestätigt"},
    )
    assert third.status_code == 200, third.text
    assert len(_events(db_session, PricingEventType.ACCEPT)) == 2
    assert (
        len(
            [r for r in db_session.scalars(select(AuditLog)).all() if r.task_id == "pricing-engine"]
        )
        == 2
    )
    feedback = db_session.scalar(select(VaultFeedback))
    assert feedback is not None
    assert feedback.price_after == Decimal(90)
    assert accepts[0].payload["feedback_id"] == str(feedback.id)


def test_confirm_without_suggestion_trail_is_captured_unpaired(make_app, db_session) -> None:
    """(d) a record nothing ever cited still records its acceptance
    (unpaired, vault-record context) — every acceptance leaves a trail."""
    client = make_app()
    _ingest(client, ORG_F, [_position("Bauschutt BM-1 abfahren", code="01.01.001", price="80")])
    record_id = _first_record_id(client, ORG_F)
    res = client.post(
        "/api/v1/pricing/confirm",
        headers={"X-Tenant-Id": ORG_F},
        json={"record_id": record_id, "price": "85"},
    )
    assert res.status_code == 200, res.text

    [accept] = _events(db_session, PricingEventType.ACCEPT)
    assert accept.original_event_id is None
    assert accept.original_confidence is None
    assert accept.position_text == "Bauschutt BM-1 abfahren"  # the record's context
    assert accept.gaeb_code == "01.01.001"
    assert accept.payload["vault_record_id"] == record_id


# -- correct -------------------------------------------------------------------


def test_correct_records_paired_edit_event_with_note(make_app, db_session) -> None:
    """(e) correct: EDIT event with corrected_price + note, paired with the
    cited suggestion event; the human set the price, the model did not."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_D)
    _ingest(client, ORG_D, _bm1_positions())
    [s] = _suggest(
        client, ORG_D, [{"position_text": BM1_TOP, "gaeb_code": "01.01.001", "unit": "t"}]
    )
    cited = s["citation"]["record_id"]
    res = client.post(
        "/api/v1/pricing/correct",
        headers={"X-Tenant-Id": ORG_D},
        json={"record_id": cited, "corrected_price": "92.5", "note": "Nachkalkulation"},
    )
    assert res.status_code == 200, res.text

    [original] = _events(db_session, PricingEventType.SUGGESTION)
    [edit] = _events(db_session, PricingEventType.EDIT)
    assert edit.original_event_id == original.id
    assert edit.original_confidence == original.confidence  # the D11 pairing
    assert edit.confidence is None  # the human set the price, not the model
    assert edit.suggestion["corrected_price"] == "92.5"
    assert edit.note == "Nachkalkulation"
    assert edit.position_text == original.position_text
    assert edit.payload["vault_record_id"] == cited
    assert edit.payload["feedback_id"] == res.json()["feedback_id"]


# -- calibration (the payoff of the trail) -------------------------------------


def test_calibration_report_real_after_suggest_confirm_flow(make_app, db_session) -> None:
    """(f) 30 honest suggest->confirm decisions through the API leave a REAL
    D11 trail: GET /pricing/calibration reports status ok with paired
    confidences and a recommendation — not insufficient_data (30 = the
    module's MIN_SAMPLE_EVENTS; no sample counts are faked)."""
    client = make_app()
    _seed(db_session)
    _de_market_org(db_session, ORG_E)
    texts = [f"{BM1_TOP} V{i}" for i in range(MIN_SAMPLE_EVENTS)]
    codes = [f"01.01.{i:03d}" for i in range(MIN_SAMPLE_EVENTS)]
    _ingest(
        client,
        ORG_E,
        [_position(text, code=code, price="80") for text, code in zip(texts, codes, strict=True)],
    )
    suggestions = _suggest(
        client,
        ORG_E,
        [
            {"position_text": text, "gaeb_code": code, "unit": "t"}
            for text, code in zip(texts, codes, strict=True)
        ],
    )
    assert len(suggestions) == MIN_SAMPLE_EVENTS
    for s in suggestions:
        assert s["citation"] is not None  # every position cites its record
        res = client.post(
            "/api/v1/pricing/confirm",
            headers={"X-Tenant-Id": ORG_E},
            json={"record_id": s["citation"]["record_id"], "price": "85"},
        )
        assert res.status_code == 200, res.text

    # The trail is real: 30 suggestion events, 30 PAIRED accept events.
    assert len(_events(db_session, PricingEventType.SUGGESTION)) == MIN_SAMPLE_EVENTS
    accepts = _events(db_session, PricingEventType.ACCEPT)
    assert len(accepts) == MIN_SAMPLE_EVENTS
    assert all(a.original_event_id is not None for a in accepts)
    assert all(a.original_confidence is not None for a in accepts)

    res = client.get("/api/v1/pricing/calibration", headers={"X-Tenant-Id": ORG_E})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ok"
    assert body["stats"]["accepts"] == MIN_SAMPLE_EVENTS
    assert body["stats"]["sample_size"] == MIN_SAMPLE_EVENTS
    # the pairing carried real confidences into the report
    assert body["stats"]["mean_confidence_accepted"] is not None
    rec = body["recommendation"]
    assert rec is not None
    assert 0.55 <= rec["threshold"] <= 0.90
    # trailing window = 20 accepts at rate 1.0 -> quality proven -> N releases
    assert rec["confirm_count_n"] == 1
