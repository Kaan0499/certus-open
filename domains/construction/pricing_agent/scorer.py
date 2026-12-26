"""Scorer with HARD vetoes (ARCHITECTURE_v3.1 D7, WS-3).

Score = w1*sim + w2*recency(valorized) + w3*(1 - variance) over the candidate
set. HARD vetoes BEAT the score (P5): veraltet (derived class obsolete at the
tender date), unit mismatch, class mismatch, k<3 — any of them forces the
flag, no matter how good the score looks.

Threshold: ``CERTUS_PRICING_THRESHOLD`` (initial=open — the default 0.75 is
a placeholder until calibration; calibration runs log into the events layer,
D11). A suggestion scores >= threshold => eligible for pre-fill+confirm (D8).
"""

from __future__ import annotations

import math
import os
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from domains.construction.domain_knowledge import classify
from domains.construction.domain_knowledge import veto as class_veto
from domains.construction.pricing_agent.retrieval import (
    MIN_K,
    RetrievalResult,
    ScoredCandidate,
)
from spec.contracts.pricing_reference import AtlasMatch, AtlasRange

#: Score threshold for pre-fill eligibility (initial=open, see module doc).
SCORE_THRESHOLD = float(os.environ.get("CERTUS_PRICING_THRESHOLD", "0.75"))

#: D7 weights (initial=open, calibratable via env for experiments).
W_SIM = float(os.environ.get("CERTUS_PRICING_W_SIM", "0.6"))
W_RECENCY = float(os.environ.get("CERTUS_PRICING_W_RECENCY", "0.25"))
W_VARIANCE = float(os.environ.get("CERTUS_PRICING_W_VARIANCE", "0.15"))

#: Recency half-life in days over the valorized record date.
_RECENCY_HALFLIFE_DAYS = 365.0


@dataclass
class ScoreResult:
    score: float = 0.0
    suggested_price: Decimal | None = None
    top: ScoredCandidate | None = None
    vetoes: list[str] = field(default_factory=list)
    soft_flags: list[str] = field(default_factory=list)
    flagged: bool = False
    variance: float = 0.0
    recency: float = 0.0
    threshold_open: bool = True  # logged into events until calibrated (D11)
    # Reference overlay (Wave 1, additive — absent match => None, no flags).
    # atlas_match is passed in by the CALLER (the agent does the lookup): the
    # scorer stays pure — no I/O, no atlas access here. reconstructed_price
    # is filled by the caller's bottom-up pass, never by the pure scorer.
    atlas_range: AtlasRange | None = None
    reconstructed_price: Decimal | None = None


def _recency(record_date: date, tender_date: date) -> float:
    days = max((tender_date - record_date).days, 0)
    return math.exp(-math.log(2) * days / _RECENCY_HALFLIFE_DAYS)


def _variance(prices: list[Decimal]) -> float:
    """Relative spread of the candidate prices (coefficient of variation)."""
    if len(prices) < 2:
        return 0.0
    values = [float(p) for p in prices]
    mean = sum(values) / len(values)
    if mean <= 0:
        return 1.0
    std = math.sqrt(sum((v - mean) ** 2 for v in values) / len(values))
    return min(std / mean, 1.0)


def score(
    query_text: str,
    query_unit: str,
    query_gaeb: str | None,
    tender_date: date,
    retrieval: RetrievalResult,
    *,
    session: Any = None,
    min_k: int = MIN_K,
    market: str = "at",
    atlas_match: AtlasMatch | None = None,
) -> ScoreResult:
    """Score the retrieval result and apply the D7 hard vetoes.

    ``market`` (P1b, default "at") selects the curated regulation rows the
    class vetoes/classification run over (domain-knowledge market switch).

    ``atlas_match`` (Wave 1, optional): an already-valorized atlas reference
    the CALLER looked up. When supplied, the valorized range travels on the
    result and a suggested price far ABOVE the reference high (+15%) gets the
    soft flag ``price-outside-atlas-range`` — WARNING-only, never a veto, the
    routing thresholds are untouched.
    """
    result = ScoreResult()

    # -- hard veto: k < min_k ------------------------------------------------
    if not retrieval.min_k_met:
        result.vetoes.append(f"k<{min_k}")

    if not retrieval.candidates:
        result.flagged = True
        return result

    top = retrieval.candidates[0]
    result.top = top
    record = top.record

    # -- hard veto: veraltet (derived class obsolete at tender date) ---------
    # A user-confirmed record carries an explicit human decision that the
    # price is still good despite an obsolete class - the class-level veto
    # must not re-fire on every suggest() once the human has spoken (the
    # confirm flow shows the veto BEFORE the human confirms).
    v = class_veto(record, tender_date, session=session, market=market)
    if v.hard and "user-confirmed" not in (record.quality or []):
        result.vetoes.extend(v.reasons)

    # -- hard veto: staleness (absolute, independent of the score weights) ---
    # Recency only decays multiplicatively; a 5+ year old price could still
    # clear the threshold on high similarity. An ABSOLUTE age veto keeps
    # stale sources out of auto-prefill entirely.
    if _recency(record.date, tender_date) < 0.1:
        result.vetoes.append(f"stale-source:{record.date.isoformat()}")

    # -- hard veto: unit mismatch --------------------------------------------
    # Canonical units must AGREE. Convertible-but-different units (t vs kg)
    # are still a mismatch for the skeleton scorer: their prices differ by
    # 1000x and auto-converting would be a silent guess (P2) — future work
    # may convert instead of vetoing (documented optimization).
    from domains.construction.parser_onlv.extensions.unit_conversion import (
        normalize_unit,
    )

    q_unit = normalize_unit(query_unit) or query_unit
    r_unit = normalize_unit(record.unit) or record.unit
    if q_unit and r_unit and q_unit != r_unit:
        result.vetoes.append(f"unit-mismatch:{q_unit}!={r_unit}")

    # -- hard veto: class mismatch (only when both classes are known) --------
    candidate_class = classify(record.position_text, tender_date, session=session, market=market)
    if (
        retrieval.query_class is not None
        and candidate_class.class_ is not None
        and retrieval.query_class != candidate_class.class_
    ):
        result.vetoes.append(
            f"class-mismatch:{retrieval.query_class_system}:{retrieval.query_class}"
            f"!={candidate_class.class_}"
        )

    # -- soft flag: low diversity (single-source monoculture) ----------------
    # If every candidate comes from the SAME source document the "evidence"
    # is one price repeated k times, not an independent market sample. This
    # is an evidence-QUALITY signal, not a wrong price: a small company's
    # entire history may legitimately live in one document. The human sees
    # the flag and decides - a hard veto here would veto whole vaults.
    k_best = retrieval.candidates[: max(min_k, 1)]
    docs = {str((c.record.provenance or {}).get("doc", "")) for c in k_best if retrieval.min_k_met}
    if len(docs) == 1 and next(iter(docs)) != "":
        result.soft_flags.append("low-diversity-single-source")

    if result.vetoes:
        result.flagged = True
        return result

    # -- weighted score over the k best candidates ---------------------------
    # NOTE: price_valorized is an explicit None check - Decimal("0") is
    # falsy, and a legitimately recorded EUR 0.00 must not fall through to
    # price_raw (it is vetoed below instead).
    prices = [
        c.record.price_valorized if c.record.price_valorized is not None else c.record.price_raw
        for c in k_best
    ]
    result.variance = _variance(prices)
    result.recency = _recency(record.date, tender_date)
    sims = [c.hybrid_sim for c in k_best]
    mean_sim = sum(sims) / len(sims)
    result.score = round(
        W_SIM * mean_sim + W_RECENCY * result.recency + W_VARIANCE * (1.0 - result.variance),
        4,
    )
    result.suggested_price = (
        record.price_valorized if record.price_valorized is not None else record.price_raw
    )
    # -- hard veto: non-positive price ----------------------------------------
    # EUR 0.00 or a negative amount is never a real market price; suggest
    # nothing rather than a plausible-looking 0.
    if result.suggested_price is not None and result.suggested_price <= 0:
        result.vetoes.append("price-non-positive")
    if result.vetoes:
        result.flagged = True
        return result

    # -- reference overlay: atlas range (soft, WARNING-only) ------------------
    # PURE: the caller did the lookup and hands the VALORIZED match in here —
    # no I/O, no threshold change; absence => no field, no flag.
    if atlas_match is not None:
        result.atlas_range = atlas_match.price_range
        if result.suggested_price is not None:
            high = atlas_match.price_range.high
            if high is not None and result.suggested_price > high * Decimal("1.15"):
                result.soft_flags.append("price-outside-atlas-range")

    result.flagged = result.score < SCORE_THRESHOLD
    return result


__all__ = [
    "MIN_K",
    "SCORE_THRESHOLD",
    "ScoreResult",
    "score",
]
