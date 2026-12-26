"""Pricing agent (ARCHITECTURE_v3.1 D6, WS-3) — model-agnostic via gateway.

- The LLM is reached ONLY through the env gateway (``app.api.llm_gateway``
  ``build_model_call``; P4: EU model is the production default). No key =>
  deterministic offline stub — the skeleton never depends on a live model.
- CoT only for borderline candidates (fast path skips the LLM entirely).
- Output: suggestion + citations (record id + provenance — P2).
- Batch + cache: key = sha256(normalized position_text | class | month).
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from functools import lru_cache
from statistics import median
from typing import TYPE_CHECKING, Any

from sqlalchemy.orm import Session

from domains.construction.parser_onlv.units import normalize_unit
from domains.construction.pricing_agent.retrieval import PricingQuery, RetrievalResult, retrieve
from domains.construction.pricing_agent.scorer import ScoreResult, score
from domains.construction.pricing_atlas import (
    default_atlas_matcher,
    region_from_market,
    valorize_match,
)
from domains.construction.skills_cards import (
    SKILLS_CARD_CONFIDENCE,
    SkillsCardRef,
    lookup_card,
    resolve_trade,
)
from domains.construction.vault import VaultRepository
from spec.contracts.pricing_reference import AtlasMatch, AtlasRange, BottomUpValidation

logger = logging.getLogger(__name__)

#: In-process cache (skeleton scope; production moves this to Redis).
_CACHE: dict[str, PricingSuggestion] = {}
_CACHE_MAX = 512

if TYPE_CHECKING:
    from domains.construction.kalkulation import KalkulationValidator


@dataclass
class PricingSuggestion:
    price: Decimal | None
    score: float
    confidence: float
    mode: str  # fast_path | cot | offline_stub | flagged | atlas_reference
    cached: bool = False
    cache_key: str = ""
    vetoes: list[str] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    citation: dict | None = None  # {record_id, provenance, gaeb_code, unit}
    candidates_used: int = 0
    # Reference overlay (Wave 1, additive): absent references => fields stay
    # None / warnings stays empty — no flags, no routing change.
    atlas_range: AtlasRange | None = None
    bottom_up: BottomUpValidation | None = None
    warnings: list[str] = field(default_factory=list)
    # Skills-Karte overlay (additive, same posture): the anonymized
    # per-trade card for this position, when one exists. Reference only —
    # EXCEPT the cold-start case (no vault candidates, no atlas), where the
    # card's median fills the price at a deliberately low confidence.
    skills_card: SkillsCardRef | None = None


@lru_cache(maxsize=1)
def _kalkulation_validator() -> KalkulationValidator:
    """The shared bottom-up validator over the packaged example fixture."""
    from domains.construction.kalkulation import KalkulationValidator

    return KalkulationValidator()


def _atlas_lookup(position_text: str, unit: str, market: str) -> AtlasMatch | None:
    """Best-effort VALORIZED atlas match (None on absence OR failure).

    The region derives from the org market (P1b: "at"|"de"), matching the
    /pricing/atlas/lookup convention. Any reference-module exception is caught
    and logged — reference data is a WARNING layer and must never break
    suggest() (nothing downstream depends on it).
    """
    try:
        match = default_atlas_matcher().match(
            position_text, unit=unit or None, region=region_from_market(market)
        )
        return None if match is None else valorize_match(match)
    except Exception:  # noqa: BLE001 - reference failure must not break pricing
        logger.warning("pricing reference: atlas lookup failed for %r", position_text)
        return None


def _bottom_up_check(price: Decimal, position_text: str, unit: str) -> BottomUpValidation | None:
    """Best-effort bottom-up validation (None on failure, never raises)."""
    try:
        return _kalkulation_validator().validate(price, position_text, unit=unit or None)
    except Exception:  # noqa: BLE001 - reference failure must not break pricing
        logger.warning("pricing reference: bottom-up validation failed for %r", position_text)
        return None


def _skills_card_lookup(session: Session, query: PricingQuery) -> SkillsCardRef | None:
    """Best-effort Skills-Karte lookup (None on absence OR failure).

    Same posture as :func:`_atlas_lookup`: the card is reference data — a
    WARNING layer that must never break suggest(). The trade resolves with
    the skills-cards resolver (the packager's own rules); an unresolvable
    query or a unit the canonical registry does not know yields None.
    """
    try:
        trade, _rationale = resolve_trade(query.gaeb_code, query.position_text)
        if trade is None:
            return None
        unit = normalize_unit(query.unit) if query.unit else None
        if unit is None:
            return None
        return lookup_card(session, trade, unit)
    except Exception:  # noqa: BLE001 - reference failure must not break pricing
        logger.warning("skills-card lookup failed for %r", query.position_text)
        return None


def cache_key(query: PricingQuery, disposal_class: str | None, month: str) -> str:
    """D6 cache key: position_text + class + month (normalized, hashed)."""
    normalized = " ".join(query.position_text.lower().split())
    raw = f"{normalized}|{disposal_class or ''}|{month}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _month_of(tender_date: date) -> str:
    return f"{tender_date.year:04d}-{tender_date.month:02d}"


def _citation(retrieval: RetrievalResult) -> dict | None:
    top = retrieval.candidates[0] if retrieval.candidates else None
    if top is None:
        return None
    record = top.record
    return {
        "record_id": str(record.id),
        "provenance": record.provenance,
        "gaeb_code": record.gaeb_code,
        "unit": record.unit,
        "hybrid_sim": top.hybrid_sim,
    }


class PricingAgent:
    """D6 pricing agent skeleton over the tenant vault."""

    def __init__(
        self,
        session: Session,
        org_id: str,
        *,
        model_call: Any | None = None,
        real_customer_data: bool = False,
        repo: VaultRepository | None = None,
    ) -> None:
        self.session = session
        self.org_id = org_id
        self.repo = repo or VaultRepository(session, org_id)
        self.model_call = model_call

    def suggest(
        self, query: PricingQuery, tender_date: date, *, market: str = "at"
    ) -> PricingSuggestion:
        retrieval = retrieve(
            self.session, self.org_id, query, tender_date, repo=self.repo, market=market
        )
        # Org-scoped cache key: the suggestion (citation included) is tenant
        # data - the text+class+month key alone would leak one org's vault
        # citation into another org's suggestion (P1b multi-tenant demo).
        key = f"{self.org_id}:{cache_key(query, retrieval.query_class, _month_of(tender_date))}"
        cached = _CACHE.get(key)
        if cached is not None:
            hit = PricingSuggestion(
                price=cached.price,
                score=cached.score,
                confidence=cached.confidence,
                mode=cached.mode,
                cached=True,
                cache_key=key,
                vetoes=list(cached.vetoes),
                flags=list(cached.flags),
                citation=cached.citation,
                candidates_used=cached.candidates_used,
                atlas_range=cached.atlas_range,
                bottom_up=cached.bottom_up,
                warnings=list(cached.warnings),
                skills_card=cached.skills_card,
            )
            return hit

        # Wave 1: the AGENT does the atlas lookup (best-effort) and hands the
        # valorized match to the pure scorer — absence => None, no flags.
        atlas_match = _atlas_lookup(query.position_text, query.unit, market)
        # Skills-Karte reference for this position (best-effort, additive).
        skills_card = _skills_card_lookup(self.session, query)
        scored = score(
            query.position_text,
            query.unit,
            query.gaeb_code,
            tender_date,
            retrieval,
            session=self.session,
            market=market,
            atlas_match=atlas_match,
        )
        suggestion = self._build_suggestion(
            query, tender_date, retrieval, scored, key, skills_card=skills_card
        )
        suggestion.skills_card = skills_card
        self._attach_references(query, scored, atlas_match, suggestion)
        if len(_CACHE) >= _CACHE_MAX:
            _CACHE.clear()
        _CACHE[key] = suggestion
        return suggestion

    def batch(
        self, queries: list[PricingQuery], tender_date: date, *, market: str = "at"
    ) -> list[PricingSuggestion]:
        """D6 batch entry point (skeleton: sequential; caching applies)."""
        return [self.suggest(q, tender_date, market=market) for q in queries]

    # -- internals -----------------------------------------------------------

    @staticmethod
    def _attach_references(
        query: PricingQuery,
        scored: ScoreResult,
        atlas_match: AtlasMatch | None,
        suggestion: PricingSuggestion,
    ) -> None:
        """Attach the Wave-1 reference overlays to a fresh suggestion (in place).

        The lookups themselves are best-effort (failures swallowed + logged in
        :func:`_atlas_lookup` / :func:`_bottom_up_check`), so this can never
        break suggest(). Absence of a match keeps the fields None and appends
        nothing. A bottom-up REVIEW adds a human-readable warning string —
        WARNING-only, never a routing input.
        """
        suggestion.atlas_range = scored.atlas_range or (
            atlas_match.price_range if atlas_match is not None else None
        )
        if suggestion.price is None:
            return
        bottom_up = _bottom_up_check(suggestion.price, query.position_text, query.unit)
        if bottom_up is None:
            return
        suggestion.bottom_up = bottom_up
        scored.reconstructed_price = bottom_up.reconstructed_price
        if bottom_up.status == "REVIEW":
            suggestion.warnings.append(
                bottom_up.message or "Bottom-up-Validierung: REVIEW — prüfen"
            )

    def _build_suggestion(
        self,
        query: PricingQuery,
        tender_date: date,
        retrieval: RetrievalResult,
        scored: ScoreResult,
        key: str,
        *,
        skills_card: SkillsCardRef | None = None,
    ) -> PricingSuggestion:
        flags = [*scored.vetoes, *scored.soft_flags]
        if retrieval.classify_flagged:
            flags.append("classify-low-confidence")
        confidence = min(
            retrieval.classify_conf,
            max((retrieval.candidates[0].hybrid_sim if retrieval.candidates else 0.0), 0.0),
        )

        if scored.flagged:
            # Cold start (Skills-Karte): with NO vault candidates the
            # scorer's refusal is an absence of knowledge, not rejected
            # evidence — and the anonymized cross-client card IS real
            # evidence with honest provenance (consented orgs, k-anonymity
            # guards, P2 citation). It fills the price at a deliberately
            # low confidence. The OTHER flagged case (candidates present
            # but vetoed) is NOT overridden: real evidence was refused and
            # the refusal stands. The atlas overlay stays what it is — a
            # parallel reference range, never a price source (Wave 1).
            if not retrieval.candidates and skills_card is not None:
                flags.append("skills-card-cold-start")
                return PricingSuggestion(
                    price=skills_card.price_mid,
                    score=scored.score,
                    confidence=SKILLS_CARD_CONFIDENCE,
                    mode="skills_card",
                    cache_key=key,
                    vetoes=list(scored.vetoes),
                    flags=flags,
                    citation=skills_card.as_citation(),
                    candidates_used=0,
                    skills_card=skills_card,
                )
            return PricingSuggestion(
                price=None,
                score=scored.score,
                confidence=round(confidence, 4),
                mode="flagged",
                cache_key=key,
                vetoes=list(scored.vetoes),
                flags=flags,
                citation=_citation(retrieval),
                candidates_used=len(retrieval.candidates),
            )

        if retrieval.fast_path:
            top = retrieval.candidates[0]
            return PricingSuggestion(
                price=scored.suggested_price,
                score=scored.score,
                confidence=max(confidence, top.hybrid_sim),
                mode="fast_path",  # exact GAEB + sim>=high => NO CoT (D5)
                cache_key=key,
                flags=flags,
                citation=_citation(retrieval),
                candidates_used=len(retrieval.candidates),
            )

        if self.model_call is not None:
            return self._cot_suggestion(query, retrieval, scored, key, flags, confidence)

        # offline deterministic stub: weighted median of the k best candidates
        prices = [
            float(
                c.record.price_valorized
                if c.record.price_valorized is not None
                else c.record.price_raw
            )
            for c in retrieval.candidates[:3]
        ]
        price = Decimal(str(median(prices))) if prices else None
        return PricingSuggestion(
            price=price,
            score=scored.score,
            confidence=round(confidence, 4),
            mode="offline_stub",
            cache_key=key,
            flags=flags,
            citation=_citation(retrieval),
            candidates_used=len(retrieval.candidates),
        )

    def _cot_suggestion(
        self,
        query: PricingQuery,
        retrieval: RetrievalResult,
        scored: ScoreResult,
        key: str,
        flags: list[str],
        confidence: float,
    ) -> PricingSuggestion:
        """Borderline path: CoT through the gateway (D6), contract-validated.

        The prompt is injection-hardened (position/comparables are delimited
        DATA) and the model output is parsed + bounded by
        :mod:`domains.construction.pricing_agent.llm_contract`: only a
        strict JSON ``{"price", "confidence", "rationale"}`` (or legacy bare
        number) is accepted, and any price outside the comparable evidence
        envelope is REJECTED (``llm-out-of-bounds``) — a hallucinated
        €999,999 can never reach a decision. On rejection/failure the
        deterministic median fallback takes over and the flag travels with
        the suggestion (nothing silent, P2).
        """
        from domains.construction.pricing_agent.llm_contract import (
            build_cot_prompt,
            median_price,
            parse_llm_price,
        )

        evidence_lines = [
            f"{c.record.position_text} [{c.record.gaeb_code}] {c.record.unit} "
            f"{c.record.price_valorized or c.record.price_raw} EUR (sim {c.hybrid_sim})"
            for c in retrieval.candidates[:5]
        ]
        system_prompt, user_prompt = build_cot_prompt(
            query.position_text, query.unit, evidence_lines
        )
        comparables = [
            float(c.record.price_valorized or c.record.price_raw) for c in retrieval.candidates[:5]
        ]
        price: Decimal | None = None
        mode = "offline_stub"
        model_call = self.model_call
        try:
            if model_call is None:  # pragma: no cover - guarded by the caller
                raise RuntimeError("no model call configured")
            raw = model_call(system_prompt, user_prompt)
            parsed = parse_llm_price(raw, comparables)
            if parsed.price is not None:
                price = parsed.price
                mode = "cot"
                if parsed.confidence is not None:
                    confidence = min(confidence, parsed.confidence)
            flags.extend(parsed.flags)
            if parsed.price is None:
                fallback = median_price(comparables)
                price = fallback if fallback is not None else scored.suggested_price
                flags.append("cot-rejected-fallback")
        except Exception:  # noqa: BLE001 - LLM failure must not break pricing
            fallback = median_price(comparables)
            price = fallback if fallback is not None else scored.suggested_price
            flags.append("cot-failed-fallback")
        return PricingSuggestion(
            price=price,
            score=scored.score,
            confidence=round(confidence, 4),
            mode=mode,
            cache_key=key,
            flags=flags,
            citation=_citation(retrieval),
            candidates_used=len(retrieval.candidates),
        )


__all__ = ["PricingAgent", "PricingSuggestion", "cache_key"]
