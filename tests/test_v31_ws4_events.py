"""WS-4 tests: events capture + feedback loop + live-position stub (D1/D11)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from db.models.data_strategy_events import PricingEvent
from db.models.enums import PricingEventType, VaultFeedbackAction
from domains.construction.domain_knowledge import seed
from domains.construction.integration import (
    feedback_loop,
    live_source,
    record_edit,
    record_flag,
    record_suggestion,
)
from domains.construction.pricing_agent import PricingAgent, PricingQuery
from domains.construction.vault import PositionInput, Provenance, ingest_positions

TENDER_EBV_ERA = date(2026, 6, 1)


def _inp(text: str, *, code: str | None, unit: str = "t", price: str = "80"):
    return PositionInput(
        position_text=text,
        gaeb_code=code,
        unit=unit,
        price_raw=price,
        date=date(2025, 3, 10),
        provenance=Provenance(source="gaeb_file", doc="tender-X81.gaeb", page=2, line=7),
        supplier="Abbruch AG",
    )


@pytest.fixture(autouse=True)
def _fresh_agent_cache():
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


@pytest.fixture()
def priced_vault(db_session, bootstrap_org):
    """Seeded vault with 3 comparable Bauschutt records."""
    seed(db_session)
    ingest_positions(
        db_session,
        bootstrap_org,
        [
            _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001"),
            _inp("Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002"),
            _inp("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003"),
        ],
    )
    return bootstrap_org


def test_suggestion_event_captures_confidence_and_citation(db_session, priced_vault) -> None:
    """D11: suggestion event stores confidence + suggestion + citation."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, priced_vault)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    event = record_suggestion(db_session, priced_vault, query, suggestion)
    assert event.event_type == PricingEventType.SUGGESTION.value
    assert event.confidence == suggestion.confidence
    assert event.position_text == query.position_text
    assert event.suggestion["mode"] == suggestion.mode
    assert event.suggestion["citation"]["provenance"]["source"] == "gaeb_file"


def test_edit_event_pairs_original_confidence(db_session, priced_vault) -> None:
    """D11 pairing: edit event references the original + its confidence."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, priced_vault)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    original = record_suggestion(db_session, priced_vault, query, suggestion)

    edited = record_edit(db_session, priced_vault, str(original.id), "92.5", note="Preis angepasst")
    assert edited.event_type == PricingEventType.EDIT.value
    assert edited.original_event_id == original.id
    assert edited.original_confidence == original.confidence
    assert edited.suggestion["corrected_price"] == "92.5"
    assert edited.confidence is None  # the human set the price, not the model


def test_flag_event_with_vetoes(db_session, bootstrap_org) -> None:
    """D11: flag events carry the hard-veto reasons."""
    query = PricingQuery(position_text="Mysterioese Position ohne Klasse", unit="t")
    event = record_flag(
        db_session, bootstrap_org, query=query, vetoes=["k<3", "unit-mismatch:t!=m³"]
    )
    assert event.event_type == PricingEventType.FLAG.value
    assert "k<3" in event.vetoes
    assert event.gaeb_code is None


def test_feedback_loop_writes_vault_and_event(db_session, priced_vault) -> None:
    """D4+D11: accept writes back to vault (user-confirmed) + paired event."""
    from db.models.vault import VaultRecord

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, priced_vault)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    original = record_suggestion(db_session, priced_vault, query, suggestion)

    record = db_session.query(VaultRecord).filter(VaultRecord.gaeb_code == "01.01.001").one()
    event, feedback = feedback_loop(
        db_session,
        priced_vault,
        original,
        VaultFeedbackAction.ACCEPTED,
        "85",
        record_id=str(record.id),
    )
    assert feedback.provenance == "user-confirmed"
    assert feedback.price_after == Decimal(85)
    db_session.refresh(record)
    assert "user-confirmed" in record.quality
    assert event.original_event_id == original.id
    assert event.original_confidence == original.confidence


def test_feedback_loop_edit_correction(db_session, priced_vault) -> None:
    """A corrected price routes through record_edit with the pairing."""
    from db.models.vault import VaultRecord

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, priced_vault)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    original = record_suggestion(db_session, priced_vault, query, suggestion)
    record = db_session.query(VaultRecord).filter(VaultRecord.gaeb_code == "01.01.001").one()
    event, _ = feedback_loop(
        db_session, priced_vault, original, "corrected", "70", record_id=str(record.id)
    )
    assert event.event_type == PricingEventType.EDIT.value
    assert event.original_confidence == original.confidence


def test_feedback_loop_rejects_unknown_action(db_session, priced_vault) -> None:
    with pytest.raises(ValueError):
        feedback_loop(
            db_session,
            priced_vault,
            PricingEvent(),
            "weird",
            "10",
            record_id="00000000-0000-0000-0000-000000000000",
        )


def test_live_position_source_is_loud_stub() -> None:
    """D1: the live interface is a STUB — calling it fails loudly, and the
    failure message points at GAEB file exchange as v1."""
    source = live_source("erplib")
    with pytest.raises(NotImplementedError) as excinfo:
        source.fetch_positions("tender-42")
    assert "GAEB file exchange" in str(excinfo.value)


def test_events_truncate_safe(db_session) -> None:
    """Events table survives the suite's truncate isolation (model present)."""
    from sqlalchemy import inspect as sa_inspect

    names = sa_inspect(db_session.bind).get_table_names()
    assert "pricing_events" in names
    assert "vault_feedback" in names
    assert "vault_records" in names
