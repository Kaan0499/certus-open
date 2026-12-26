"""Cold-start hierarchy (ARCHITECTURE_v3.1 D9, WS-6).

> D9 Cold start: own vault → consented aggregate benchmark → supplier RFQ →
> manual.

Wave 1 (pricing references) adds an ATLAS level between the consented
aggregate stub and the supplier RFQ: when the vault is flagged and no
consented aggregate exists, a match in the packaged reference atlas
yields a FLAGGED reference estimate (valorized mid price, LOW confidence — a
market reference, not a confirmed quote). No atlas match => the level is
transparent and the walk continues to RFQ/manual exactly as before.

The resolver walks the hierarchy in order and returns the FIRST runnable
level. Non-goals honored: the cross-tenant aggregate LAYER is a non-goal of
this build — the aggregate step is a consent-gated STUB (it only reports
availability; no benchmark computation happens here). The consent gate
reuses the dataset consent machinery (``consent_status=granted`` only).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from sqlalchemy.orm import Session

from db.models.dataset_artifact import DatasetArtifact
from db.models.enums import ConsentStatus
from domains.construction.pricing_agent import (
    PricingAgent,
    PricingQuery,
    PricingSuggestion,
)

logger = logging.getLogger(__name__)

#: The D9 order — index = precedence. Wave 1 slots the ATLAS reference level
#: between the consented-aggregate stub and the supplier RFQ (the RFQ asks
#: suppliers for a price the atlas may already reference — reference first).
LEVEL_ORDER = ("own_vault", "consented_aggregate_benchmark", "atlas", "supplier_rfq", "manual")


class ColdStartLevel(str, Enum):
    OWN_VAULT = "own_vault"
    CONSENTED_AGGREGATE_BENCHMARK = "consented_aggregate_benchmark"
    ATLAS = "atlas"
    SUPPLIER_RFW = "supplier_rfq"
    MANUAL = "manual"


@dataclass
class ColdStartDecision:
    level: ColdStartLevel
    suggestion: object | None = None  # PricingSuggestion (own_vault or atlas)
    reasons: list[str] = field(default_factory=list)
    next_action: str = ""  # suggest | benchmark_stub | rfq | manual
    rfq_payload: dict | None = None


def consented_benchmark_available(session: Session, org_id: str) -> bool:
    """True when the org has at least one GRANTED (consented) dataset.

    The consent gate reuses the repo's DSGVO flow: ``pending``/``revoked``
    artifacts never unlock the aggregate benchmark (same rule as
    ``core.dataset.consent.assert_usable``).
    """
    import uuid as _u

    rows = (
        session.query(DatasetArtifact)
        .filter(
            DatasetArtifact.org_id == _u.UUID(str(org_id)),
            DatasetArtifact.consent_status == ConsentStatus.GRANTED,
        )
        .count()
    )
    return rows > 0


def _atlas_estimate(query: PricingQuery, market: str) -> PricingSuggestion | None:
    """Best-effort atlas reference estimate for the D9 atlas level.

    Region derives from the org market (P1b); a region with no atlas entries
    yields None — never a cross-market guess. Any reference failure is caught
    and logged: the atlas is a WARNING-layer, its absence must not break D9.
    """
    from domains.construction.pricing_atlas import (
        default_atlas_matcher,
        region_from_market,
        valorize_match,
    )

    try:
        match = default_atlas_matcher().match(
            query.position_text, unit=query.unit or None, region=region_from_market(market)
        )
        if match is None:
            return None
        valorized = valorize_match(match)
    except Exception:  # noqa: BLE001 - reference failure must not break D9
        logger.warning("pricing reference: atlas estimate failed for %r", query.position_text)
        return None
    return PricingSuggestion(
        price=valorized.price_range.mid,
        score=0.0,
        # LOW confidence by construction: a market REFERENCE price, never a
        # confirmed quote (same stance as the atlas vault seeding).
        confidence=0.3,
        mode="atlas_reference",
        flags=["atlas-reference", f"atlas-source:{match.source}"],
        citation={
            "source": "atlas",
            "atlas_code": match.atlas_code,
            "position_text": match.position_text,
            "unit": match.unit,
            "region": match.region,
            "note": f"referenzpreis {match.source}",
        },
    )


def resolve_cold_start(
    session: Session,
    org_id: str,
    query: PricingQuery,
    tender_date: date,
    *,
    allow_rfq: bool = True,
    agent: PricingAgent | None = None,
    market: str = "at",
) -> ColdStartDecision:
    """Walk own-vault → consented-aggregate → atlas → RFQ → manual (D9 + W1).

    ``market`` (P1b, default "at") selects the org's procurement market; it
    threads into the agent and region-gates the atlas level. Existing callers
    keep the Austrian default unchanged.
    """
    agent = agent or PricingAgent(session, org_id)
    suggestion = agent.suggest(query, tender_date, market=market)

    if suggestion.mode != "flagged":
        return ColdStartDecision(
            level=ColdStartLevel.OWN_VAULT,
            suggestion=suggestion,
            reasons=["own-vault-hit"],
            next_action="suggest",
        )

    reasons = ["own-vault-flagged-or-empty", *suggestion.vetoes, *suggestion.flags]

    if consented_benchmark_available(session, org_id):
        return ColdStartDecision(
            level=ColdStartLevel.CONSENTED_AGGREGATE_BENCHMARK,
            reasons=[*reasons, "consent-granted-for-aggregate"],
            next_action="benchmark_stub",
        )

    atlas_estimate = _atlas_estimate(query, market)
    if atlas_estimate is not None:
        return ColdStartDecision(
            level=ColdStartLevel.ATLAS,
            suggestion=atlas_estimate,
            reasons=[*reasons, "atlas-reference-hit"],
            next_action="suggest",
        )

    if allow_rfq:
        return ColdStartDecision(
            level=ColdStartLevel.SUPPLIER_RFW,
            reasons=[*reasons, "no-consented-aggregate"],
            next_action="rfq",
            rfq_payload={
                "position_text": query.position_text,
                "unit": query.unit,
                # T04/T05 reuse: price request + outreach + response ingest.
                "reuse": ["T04 outreach/dispatcher", "T05 response_ingest"],
            },
        )

    return ColdStartDecision(
        level=ColdStartLevel.MANUAL,
        reasons=[*reasons, "rfq-disabled"],
        next_action="manual",
    )


__all__ = [
    "LEVEL_ORDER",
    "ColdStartDecision",
    "ColdStartLevel",
    "consented_benchmark_available",
    "resolve_cold_start",
]
