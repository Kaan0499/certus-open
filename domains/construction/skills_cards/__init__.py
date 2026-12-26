"""Skills-Karten (skills cards): anonymized per-trade price knowledge.

The concept, based on written consent: consented
client price data becomes anonymized per-Gewerk aggregate cards that
improve everyone's price suggestions. This package is the whole chain:

- ``resolver`` — vault record → canonical ``Trade`` (the packager's own
  LB-HB LG map + keyword rules; unresolvable records are excluded, never
  forced).
- ``builder`` — the PURE aggregation core: consent-scope filtering,
  structural anonymization (only trade/unit/statistics/counts ever leave),
  k-anonymity guards (>= 2 orgs, >= 8 samples per card).
- ``service`` — the privileged operator rebuild job (cross-tenant read,
  bounded to the anonymized aggregate by construction) and the runtime
  ``lookup_card`` for the pricing agent / API.
"""

from domains.construction.skills_cards.builder import (
    BuildCounts,
    CardAggregate,
    ConsentRow,
    build_cards,
)
from domains.construction.skills_cards.resolver import resolve_trade
from domains.construction.skills_cards.service import (
    SKILLS_CARD_CONFIDENCE,
    RebuildReport,
    SkillsCardRef,
    active_scopes,
    lookup_card,
    rebuild_skills_cards,
)

__all__ = [
    "SKILLS_CARD_CONFIDENCE",
    "BuildCounts",
    "CardAggregate",
    "ConsentRow",
    "RebuildReport",
    "SkillsCardRef",
    "active_scopes",
    "build_cards",
    "lookup_card",
    "rebuild_skills_cards",
    "resolve_trade",
]
