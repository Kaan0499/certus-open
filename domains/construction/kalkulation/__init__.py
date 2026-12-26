"""Kalkulation — bottom-up price reference for site overhead positions.

Wave 1 of the pricing-reference integration (packaged data is invented):
reconstructs unit prices bottom-up from rates + Zuschlag and soft-checks a
suggested price against the reconstruction (OK | REVIEW, never a hard KO).
"""

from __future__ import annotations

from .builder import KalkulationBuilder, KalkulationResult
from .rules import Build, BuildLine, RateEntry, RuleRow, RulesBundle, load_fixture
from .seed import seed_reference_table
from .validator import KalkulationValidator

__all__ = [
    "Build",
    "BuildLine",
    "KalkulationBuilder",
    "KalkulationResult",
    "KalkulationValidator",
    "RateEntry",
    "RuleRow",
    "RulesBundle",
    "load_fixture",
    "seed_reference_table",
]
