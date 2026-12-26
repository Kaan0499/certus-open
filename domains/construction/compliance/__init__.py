"""T07: Deterministic compliance rulebook — PricedLV -> ComplianceReport.

Re-exports from rulebook.py:
  - run_rulebook: main entry point (all rules except R8)
  - compare_round_trip: R8 round-trip equivalence predicate
  - RULE_CODES: list of all rule codes
  - RULEBOOK: code -> (domain, description) registry
  - RULE_MARKETS: code -> market tag (P1c; absent = all markets)
"""

from .rulebook import (
    RULE_CODES,
    RULE_MARKETS,
    RULEBOOK,
    compare_round_trip,
    run_rulebook,
)

__all__ = [
    "RULEBOOK",
    "RULE_CODES",
    "RULE_MARKETS",
    "compare_round_trip",
    "run_rulebook",
]
