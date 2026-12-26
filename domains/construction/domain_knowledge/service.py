"""Domain-Knowledge-Agent API (ARCHITECTURE_v3.1 D2, WS-1).

``classify(text, date) -> (class, conf, veraltet)`` and
``veto(record, tender_date) -> HARD flag when record.class is obsolete at
the tender date``. Two hard rules from the binding addendum:

- ``conf < threshold => flag`` — the agent NEVER guesses (P2 trust).
- hard vetoes beat scores (P5) — an obsolete class is a HARD veto, not a
  score penalty.

The classifier is deliberately a deterministic keyword/code matcher over the
curated class tables — a calibration-first skeleton, not an ML claim. Data
source: the seed rows in-memory, or the ``regulation_classes`` table when a
session is passed (curated DB wins).

Synonym resolution (corpus §6.1): when text mentions a synonym/canonical
material term that maps to a bridge class (``canonical_class_map``), that
class scores ``SYNONYM_MATCH_SCORE`` — below an explicit code mention (1.0),
above the classification threshold. Longer codes win score ties (so a "DK
III" mention is never clasified as "DK I" by substring accident).
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Protocol

from sqlalchemy.orm import Session

from db.models.domain_knowledge import Facility, RegulationClass
from db.models.enums import DEFAULT_MARKET, MARKETS
from domains.construction.disposal.distance import road_distance_km
from domains.construction.domain_knowledge.seed import CORPUS, SEED_CLASSES, ClassRow

#: Below this confidence classify returns class=None and ``flagged=True``
#: (D2: "conf<threshold => flag (never guess)"). initial=open — calibration
#: target logged in the events layer (D11); env-tunable for calibration runs.
CLASSIFY_CONF_THRESHOLD = float(os.environ.get("CERTUS_CLASSIFY_CONF_THRESHOLD", "0.6"))

#: Score of a curated synonym→canonical→bridge-class signal. Deliberately
#: BELOW an explicit code mention (1.0) and ABOVE the classify threshold —
#: a curated synonym is strong evidence, but never stronger than the code.
SYNONYM_MATCH_SCORE = 0.9

#: canonical material term → bridge class code (corpus canonical_class_map).
CANONICAL_CLASS_MAP: dict[str, str] = dict(CORPUS.canonical_class_map)
_BRIDGE_BY_LOWER = {k.lower(): v for k, v in CANONICAL_CLASS_MAP.items()}

#: canonical term → all its synonym terms (corpus synonyms, lowercased).
SYNONYMS: dict[str, tuple[str, ...]] = {
    s.canonical.lower(): tuple(t.lower() for t in s.terms) for s in CORPUS.synonyms
}


class _PositionLike(Protocol):
    """The record protocol for ``veto`` (spec's ``record.class`` is DERIVED)."""

    position_text: str


@dataclass(frozen=True)
class ClassifyResult:
    """(class, conf, veraltet) + the flag bit mandated by D2."""

    class_: str | None
    system: str | None
    conf: float
    veraltet: bool
    flagged: bool
    reason: str | None = None


@dataclass(frozen=True)
class VetoResult:
    """HARD veto verdict (P5). ``hard=True`` forces a flag downstream (D7)."""

    hard: bool
    reasons: list[str] = field(default_factory=list)
    veraltet: bool = False
    class_: str | None = None
    conf: float = 0.0


def _code_variants(code: str) -> list[str]:
    """ "Z-1" matches "Z-1", "Z 1", "Z1"; "BM-1" likewise (case-insensitive)."""
    base = code.lower()
    parts = base.split("-", 1)
    if len(parts) == 2:
        prefix, suffix = parts
        return [base, f"{prefix} {suffix}", f"{prefix}{suffix}"]
    return [base]


def _label_keywords(label: str) -> set[str]:
    return {w for w in label.lower().split() if len(w) >= 4}


def _market(market: str | None) -> str:
    """Normalize the market param (P1b): unknown/None falls back to the
    default ("at") so an invalid value can never widen the row set."""
    return market if market in MARKETS else DEFAULT_MARKET


def _rows_from_db(session: Session, market: str) -> list[ClassRow]:
    rows = session.query(RegulationClass).filter(RegulationClass.market == market).all()
    return [
        ClassRow(
            system=r.system,
            code=r.code,
            label=r.label,
            effective_from=r.effective_from,
            obsolete_from=r.obsolete_from,
            market=r.market,
        )
        for r in rows
    ]


def _seed_rows(market: str) -> list[ClassRow]:
    """The curated in-memory seed, restricted to one market."""
    return [row for row in SEED_CLASSES if row.market == market]


def classify(
    text: str,
    on_date: date | None = None,
    *,
    session: Session | None = None,
    market: str = DEFAULT_MARKET,
) -> ClassifyResult:
    """Classify free text into a curated disposal class (D2).

    Returns ``(class, conf, veraltet)`` shape: when ``conf`` is below the
    threshold the result is FLAGGED and ``class_`` is None — never guess.
    ``market`` (P1b, default "at") restricts the candidate rows to the
    org's procurement market ("de" = EBV/LAGA/TRB/DepV/AltholzV, "at" =
    OEBRV); the curated tables carry the tag in the corpus YAML.
    """
    market = _market(market)
    on_date = on_date or date.today()
    rows = _rows_from_db(session, market) if session is not None else _seed_rows(market)
    # Longest code first: score ties resolve to the MOST SPECIFIC code, so
    # "DK I" never beats "DK III" via substring accident ("a i" ⊂ "a iv").
    rows.sort(key=lambda r: len(r.code), reverse=True)
    haystack = text.lower()

    # Curated synonym signals: canonical material term (or any of its
    # synonym terms) present in the text → bridge class candidate.
    bridge_scores: dict[str, float] = {}
    for canonical, terms in SYNONYMS.items():
        code = _BRIDGE_BY_LOWER.get(canonical)
        if code is None:
            continue  # no curated bridge for this canonical — keyword path only
        if canonical in haystack or any(t in haystack for t in terms):
            bridge_scores[code] = max(bridge_scores.get(code, 0.0), SYNONYM_MATCH_SCORE)

    best: ClassRow | None = None
    best_score = 0.0
    for row in rows:
        if on_date < row.effective_from:
            # A class not yet in force at the query date is not a candidate
            # (no anachronistic classifications). Obsolete classes REMAIN
            # candidates — classifying into them yields veraltet=True, the
            # hard-veto signal the veto() API reads (P5).
            continue
        score = bridge_scores.get(row.code, 0.0)
        if any(variant in haystack for variant in _code_variants(row.code)):
            score = max(score, 1.0)  # explicit code mention: decisive signal
        else:
            hits = _label_keywords(row.label) & {
                w for w in haystack.replace("-", " ").split() if len(w) >= 4
            }
            if hits:
                score = max(score, 0.5 * len(hits) / max(len(_label_keywords(row.label)), 1))
        if score > best_score:
            best, best_score = row, score

    conf = round(min(best_score, 0.99), 4)
    if best is None or conf < CLASSIFY_CONF_THRESHOLD:
        return ClassifyResult(
            class_=None,
            system=best.system if best else None,
            conf=conf,
            veraltet=False,
            flagged=True,
            reason="classify-confidence-below-threshold",
        )

    veraltet = best.obsolete_from is not None and on_date >= best.obsolete_from
    return ClassifyResult(
        class_=best.code,
        system=best.system,
        conf=conf,
        veraltet=veraltet,
        flagged=False,
        reason=f"veraltet:{best.system}:{best.code}" if veraltet else None,
    )


def _position_text(record: Any) -> str:
    text = getattr(record, "position_text", None)
    if text is None and isinstance(record, dict):
        text = record.get("position_text")
    if text is None:
        raise TypeError("record must expose position_text (attribute or dict key)")
    return str(text)


def veto(
    record: Any,
    tender_date: date,
    *,
    session: Session | None = None,
    market: str = DEFAULT_MARKET,
) -> VetoResult:
    """HARD flag when the record's derived class is obsolete at tender date.

    ``record.class`` is not a stored column (D4) — it is DERIVED here via
    :func:`classify` over ``record.position_text`` (the Domain-Knowledge-
    Agent's job). Low classify confidence is NOT a veto: it becomes a flag
    downstream (D7 keeps the veto set: veraltet, unit mismatch, class
    mismatch, k<3). ``market`` (P1b, default "at") selects the regulation
    rows the derivation runs over — a DE-only class can never veto an AT
    record and vice versa.
    """
    result = classify(_position_text(record), tender_date, session=session, market=market)
    if not result.flagged and result.veraltet and result.class_:
        return VetoResult(
            hard=True,
            reasons=[result.reason or "veraltet"],
            veraltet=True,
            class_=result.class_,
            conf=result.conf,
        )
    return VetoResult(
        hard=False,
        reasons=[],
        veraltet=result.veraltet,
        class_=result.class_,
        conf=result.conf,
    )


@dataclass(frozen=True)
class FacilityHit:
    """One facility match of the class+distance lookup.

    ``distance_km`` is the D10 road-distance approximation; facilities
    WITHOUT coordinates sort last and keep ``distance_km=None`` (a missing
    distance is surfaced, never invented — P2).
    """

    facility: Facility
    distance_km: float | None


def find_facilities(
    session: Session,
    *,
    org_id: Any,
    class_code: str,
    lat: float,
    lon: float,
    max_km: float | None = None,
) -> list[FacilityHit]:
    """Facilities of ONE tenant accepting ``class_code``, ranked by road distance.

    Facilities are tenant data (Facility.org_id — D2/D10): the lookup filters
    to the caller's org, then to facilities whose accepted-classes list
    contains ``class_code`` (exact match), then — when ``max_km`` is given —
    to the D10 road-distance radius. Coordinates-less facilities are kept
    with ``distance_km=None`` and sort after all ranked ones (loud, not lost).
    """
    hits: list[FacilityHit] = []
    facilities = session.query(Facility).filter(Facility.org_id == org_id).all()
    for facility in facilities:
        if class_code not in (facility.classes or []):
            continue
        if facility.lat is None or facility.lon is None:
            hits.append(FacilityHit(facility=facility, distance_km=None))
            continue
        distance = road_distance_km(lat, lon, facility.lat, facility.lon)
        if max_km is not None and distance > max_km:
            continue
        hits.append(FacilityHit(facility=facility, distance_km=distance))
    hits.sort(
        key=lambda hit: (
            hit.distance_km is None,
            hit.distance_km if hit.distance_km is not None else 0.0,
        )
    )
    return hits


__all__ = [
    "CANONICAL_CLASS_MAP",
    "CLASSIFY_CONF_THRESHOLD",
    "SYNONYMS",
    "SYNONYM_MATCH_SCORE",
    "ClassifyResult",
    "FacilityHit",
    "VetoResult",
    "classify",
    "find_facilities",
    "veto",
]
