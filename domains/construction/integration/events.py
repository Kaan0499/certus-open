"""Data-strategy events capture (ARCHITECTURE_v3.1 D11, WS-4).

Every suggestion leaves a trail — suggestion → confidence → accept/edit/flag
— feeding calibration (D11). The EDIT event pairs with its ORIGINAL
suggestion event (``original_event_id``) and carries the original confidence
so calibration can compare human-corrected prices against what the model
believed at suggestion time.

The accept/edit path doubles as the D4 feedback write-back into the vault
(provenance=user-confirmed) — one trail, two consumers (calibration + vault).
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from db.models.data_strategy_events import PricingEvent
from db.models.enums import PricingEventType, VaultFeedbackAction
from domains.construction.pricing_agent.agent import PricingSuggestion
from domains.construction.pricing_agent.retrieval import PricingQuery
from domains.construction.vault import Valorizer, VaultRepository


def record_suggestion(
    session: Session,
    org_id: str,
    query: PricingQuery,
    suggestion: PricingSuggestion,
    *,
    extra: dict | None = None,
) -> PricingEvent:
    """D11 ``suggestion`` (+confidence) event for a priced position."""
    event = PricingEvent(
        org_id=_uuid(org_id),
        event_type=PricingEventType.SUGGESTION.value,
        position_text=query.position_text,
        gaeb_code=query.gaeb_code,
        confidence=suggestion.confidence,
        suggestion={
            "price": str(suggestion.price) if suggestion.price is not None else None,
            "score": suggestion.score,
            "mode": suggestion.mode,
            "cache_key": suggestion.cache_key,
            "citation": suggestion.citation,
        },
        vetoes=list(suggestion.vetoes),
        payload=extra,
    )
    session.add(event)
    session.flush()
    return event


def record_flag(
    session: Session,
    org_id: str,
    *,
    query: PricingQuery | None = None,
    vetoes: list[str] | None = None,
    note: str | None = None,
) -> PricingEvent:
    """D11 ``flag`` event (vetoes/quality reasons — hard vetoes beat scores)."""
    event = PricingEvent(
        org_id=_uuid(org_id),
        event_type=PricingEventType.FLAG.value,
        position_text=query.position_text if query else None,
        gaeb_code=query.gaeb_code if query else None,
        vetoes=list(vetoes or []),
        note=note,
    )
    session.add(event)
    session.flush()
    return event


def record_accept(
    session: Session,
    org_id: str,
    original_event_id: str,
    *,
    note: str | None = None,
) -> PricingEvent:
    """D11 ``accept`` event, paired with the original suggestion event."""
    original = _original(session, org_id, original_event_id)
    event = PricingEvent(
        org_id=_uuid(org_id),
        event_type=PricingEventType.ACCEPT.value,
        original_event_id=original.id,
        original_confidence=original.confidence,
        position_text=original.position_text,
        gaeb_code=original.gaeb_code,
        note=note,
    )
    session.add(event)
    session.flush()
    return event


def record_edit(
    session: Session,
    org_id: str,
    original_event_id: str,
    corrected_price: str | float,
    *,
    note: str | None = None,
) -> PricingEvent:
    """D11 ``edit`` event with edit+original-confidence pairing."""
    original = _original(session, org_id, original_event_id)
    event = PricingEvent(
        org_id=_uuid(org_id),
        event_type=PricingEventType.EDIT.value,
        original_event_id=original.id,
        original_confidence=original.confidence,  # the PAIRING D11 mandates
        confidence=None,  # the human set the price, the model did not
        position_text=original.position_text,
        gaeb_code=original.gaeb_code,
        suggestion={"corrected_price": str(corrected_price)},
        note=note,
    )
    session.add(event)
    session.flush()
    return event


def feedback_loop(
    session: Session,
    org_id: str,
    original_event: PricingEvent,
    action: VaultFeedbackAction | str,
    confirmed_price: str | float,
    *,
    record_id: str,
    note: str | None = None,
) -> tuple[PricingEvent, Any]:
    """Close the loop (D4+D11): write the price back into the vault AND log
    the accept/edit event (edit pairs with the original + its confidence)."""
    action = action.value if isinstance(action, VaultFeedbackAction) else str(action)
    if action not in {VaultFeedbackAction.ACCEPTED.value, VaultFeedbackAction.CORRECTED.value}:
        raise ValueError(f"invalid feedback action: {action!r}")
    repo = VaultRepository(session, org_id, valorizer=Valorizer())
    feedback = repo.write_back(record_id, action, confirmed_price, note=note)
    if action == VaultFeedbackAction.ACCEPTED.value:
        event = record_accept(session, org_id, str(original_event.id), note=note)
    else:
        event = record_edit(session, org_id, str(original_event.id), confirmed_price, note=note)
    event.payload = {"feedback_id": str(feedback.id), "vault_record_id": str(record_id)}
    session.flush()
    return event, feedback


def _original(session: Session, org_id: str, event_id: str) -> PricingEvent:

    event = (
        session.query(PricingEvent)
        .filter(
            PricingEvent.id == uuid.UUID(str(event_id)),
            PricingEvent.org_id == uuid.UUID(str(org_id)),
        )
        .one_or_none()
    )
    if event is None:
        raise ValueError(f"original pricing event {event_id} not found in org {org_id}")
    return event


def _uuid(org_id: str) -> uuid.UUID:

    return uuid.UUID(str(org_id))


__all__ = [
    "feedback_loop",
    "record_accept",
    "record_edit",
    "record_flag",
    "record_suggestion",
]
