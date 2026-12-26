"""Domain-Knowledge-Agent (ARCHITECTURE_v3.1 D2, WS-1 + research ingestion)."""

from __future__ import annotations

from domains.construction.domain_knowledge.corpus import (
    CONFIDENCE_TAGS,
    Corpus,
    load_corpus,
)
from domains.construction.domain_knowledge.seed import (
    CORPUS,
    EBV_EFFECTIVE_FROM,
    SEED_CLASSES,
    ClassRow,
    seed,
)
from domains.construction.domain_knowledge.service import (
    CANONICAL_CLASS_MAP,
    CLASSIFY_CONF_THRESHOLD,
    SYNONYMS,
    ClassifyResult,
    FacilityHit,
    VetoResult,
    classify,
    find_facilities,
    veto,
)

__all__ = [
    "CANONICAL_CLASS_MAP",
    "CLASSIFY_CONF_THRESHOLD",
    "CONFIDENCE_TAGS",
    "CORPUS",
    "EBV_EFFECTIVE_FROM",
    "SEED_CLASSES",
    "SYNONYMS",
    "ClassRow",
    "ClassifyResult",
    "Corpus",
    "FacilityHit",
    "VetoResult",
    "classify",
    "find_facilities",
    "load_corpus",
    "seed",
    "veto",
]
