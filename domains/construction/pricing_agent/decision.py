"""Decision routing (ARCHITECTURE_v3.1 D8, WS-3).

- high + no veto  => ``prefill_confirm``: pre-fill the EP + citation and
  require HUMAN CONFIRMATION (P2: auto-fill = pre-fill + human confirm until
  calibrated). The first N REAL acceptances (from the vault feedback history)
  are always confirmed; afterwards a risk-based sampling hook takes over
  (stub: sample rate = 1 - confidence).
- else (flag)     => supplier RFQ (reuse T04/T05 outreach) when there is
  candidate context to ask about, else ``manual`` (cold start, D9).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

from domains.construction.pricing_agent.agent import PricingSuggestion

#: D8: number of initial human confirmations before risk-based sampling.
#: OPEN (human): N confirm-count.
CONFIRM_COUNT_N = int(os.environ.get("CERTUS_PRICING_CONFIRM_N", "5"))


@dataclass
class DecisionRoute:
    action: str  # prefill_confirm | supplier_rfq | manual
    human_confirm: bool = False
    ep: Any | None = None  # the pre-filled Einheitspreis
    citation: dict | None = None
    flags: list[str] = field(default_factory=list)
    rfq_payload: dict | None = None
    sample_rate: float | None = None  # risk-based sampling after N confirms
    reason: str = ""


def route(suggestion: PricingSuggestion, *, confirmed_count: int = 0) -> DecisionRoute:
    """Route a suggestion to pre-fill+confirm, RFQ or manual (D8).

    ``confirmed_count`` is the number of REAL human acceptances in this org's
    vault feedback history (supplied by the caller from the DB). The first
    ``CONFIRM_COUNT_N`` acceptances always require explicit confirmation;
    afterwards risk-based sampling by confidence.
    """
    if suggestion.price is None or "flagged" in (suggestion.mode,):
        flags = list(suggestion.vetoes) + list(suggestion.flags)
        if suggestion.candidates_used > 0:
            return DecisionRoute(
                action="supplier_rfq",
                flags=flags,
                rfq_payload={
                    "position_text_hint": (suggestion.citation or {}).get("gaeb_code"),
                    "unit": (suggestion.citation or {}).get("unit"),
                    "vetoes": flags,
                    # T04/T05 reuse point: PriceRequest + outreach adapter.
                    "reuse": ["T04 outreach/dispatcher", "T05 response_ingest"],
                },
                reason="flagged-with-vault-context",
            )
        return DecisionRoute(action="manual", flags=flags, reason="no-vault-context")

    if confirmed_count < CONFIRM_COUNT_N:
        return DecisionRoute(
            action="prefill_confirm",
            human_confirm=True,
            ep=suggestion.price,
            citation=suggestion.citation,
            reason=f"initial-confirm-{confirmed_count + 1}-of-{CONFIRM_COUNT_N}",
        )
    # after N confirmations: risk-based sampling (stub) — low confidence
    # positions still require confirmation.
    sample_rate = round(1.0 - min(suggestion.confidence, 1.0), 4)
    needs_confirm = sample_rate >= 0.2
    return DecisionRoute(
        action="prefill_confirm",
        human_confirm=needs_confirm,
        ep=suggestion.price,
        citation=suggestion.citation,
        sample_rate=sample_rate,
        reason="risk-based-sampling" if needs_confirm else "auto-accepted-sample",
    )


__all__ = ["CONFIRM_COUNT_N", "DecisionRoute", "route"]
