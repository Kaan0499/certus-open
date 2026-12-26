"""Hybrid retrieval skeleton (ARCHITECTURE_v3.1 D5, WS-3).

Hybrid = semantic (embedding cosine over the org's vault) + GAEB-fuzzy
(code/token similarity, rapidfuzz). Rules from the binding addendum:

- ``min_k=3``: fewer than k usable candidates => NOT eligible for auto-fill
  consideration (a hard veto downstream).
- Fast path: exact GAEB match AND hybrid sim >= SIM_HIGH => return without
  CoT (D5/D6).

Production scale-up (documented skeleton limit): candidates are fetched
org-scoped and scored in Python. On a pgvector-enabled server the semantic
leg switches to ``ORDER BY embedding <=> :q`` without changing this API.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date

from rapidfuzz import fuzz
from sqlalchemy.orm import Session

from db.models.vault import VaultRecord
from domains.construction.domain_knowledge import classify
from domains.construction.vault import VaultRepository, cosine, embed_text

#: Hybrid sim >= SIM_HIGH + exact GAEB match => fast path (D5).
SIM_HIGH = float(os.environ.get("CERTUS_RETRIEVAL_SIM_HIGH", "0.75"))

#: Minimum usable candidates for auto-fill consideration (D5; hard veto D7).
MIN_K = int(os.environ.get("CERTUS_RETRIEVAL_MIN_K", "3"))

#: Hybrid blend: semantic vs GAEB-fuzzy (initial, documented, calibratable).
W_SEMANTIC = 0.6
W_GAEB_FUZZY = 0.4


@dataclass(frozen=True)
class PricingQuery:
    """The position to price (the tender line the agent is asked about)."""

    position_text: str
    gaeb_code: str | None = None
    unit: str = ""
    project: str | None = None

    @property
    def month(self) -> str | None:
        return None  # month comes from the tender date, set by the caller


@dataclass
class ScoredCandidate:
    record: VaultRecord
    semantic_sim: float
    gaeb_sim: float
    hybrid_sim: float


@dataclass
class RetrievalResult:
    candidates: list[ScoredCandidate] = field(default_factory=list)
    query_class: str | None = None
    query_class_system: str | None = None
    classify_conf: float = 0.0
    classify_flagged: bool = False
    min_k_met: bool = False
    fast_path: bool = False
    fast_path_record_id: str | None = None


def _gaeb_similarity(query: PricingQuery, record: VaultRecord) -> float:
    """GAEB-fuzzy leg: exact code is decisive; else fuzzy on code+text."""
    if query.gaeb_code and record.gaeb_code:
        if query.gaeb_code == record.gaeb_code:
            return 1.0
        return fuzz.ratio(query.gaeb_code.lower(), record.gaeb_code.lower()) / 100.0 * 0.9
    # no codes: fall back to text token similarity (weaker leg)
    return (
        fuzz.token_set_ratio(query.position_text.lower(), record.position_text.lower())
        / 100.0
        * 0.6
    )


def retrieve(
    session: Session,
    org_id: str,
    query: PricingQuery,
    tender_date: date,
    *,
    min_k: int = MIN_K,
    repo: VaultRepository | None = None,
    market: str = "at",
) -> RetrievalResult:
    """Hybrid semantic+GAEB-fuzzy retrieval over the tenant vault (D5).

    ``market`` (P1b, default "at") selects the curated regulation rows the
    query classification runs over (domain-knowledge market switch).
    """
    repo = repo or VaultRepository(session, org_id)
    result = RetrievalResult()

    classified = classify(query.position_text, tender_date, session=session, market=market)
    result.query_class = classified.class_
    result.query_class_system = classified.system
    result.classify_conf = classified.conf
    result.classify_flagged = classified.flagged

    query_embedding = embed_text(query.position_text)
    for record in repo.candidates(limit=200):
        semantic = cosine(query_embedding, record.embedding)
        gaeb = _gaeb_similarity(query, record)
        hybrid = W_SEMANTIC * semantic + W_GAEB_FUZZY * gaeb
        result.candidates.append(
            ScoredCandidate(
                record=record,
                semantic_sim=round(semantic, 4),
                gaeb_sim=round(gaeb, 4),
                hybrid_sim=round(hybrid, 4),
            )
        )

    usable = [c for c in result.candidates if c.hybrid_sim > 0]
    usable.sort(key=lambda c: c.hybrid_sim, reverse=True)
    result.candidates = usable
    result.min_k_met = len(usable) >= min_k

    if query.gaeb_code:
        exact = [
            c for c in usable if c.record.gaeb_code == query.gaeb_code and c.hybrid_sim >= SIM_HIGH
        ]
        if exact:
            result.fast_path = True
            result.fast_path_record_id = str(exact[0].record.id)
    return result


__all__ = [
    "MIN_K",
    "SIM_HIGH",
    "PricingQuery",
    "RetrievalResult",
    "ScoredCandidate",
    "retrieve",
]
