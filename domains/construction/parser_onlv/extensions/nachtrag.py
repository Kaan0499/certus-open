"""Nachtrag (supplementary LV) delta skeleton (WS-5).

A Nachtrag adds/removes/changes positions of a base LV. `diff_lv` computes
the delta between the base and the supplementary structure so downstream
governance (D3 ingestion, provenance) can ingest exactly the delta — with
the Nachtrag document as provenance source.

Skeleton scope: pure dataclasses, no XML parsing (the existing parser
adapters produce the position lists); every change is REPORTED, nothing is
silently merged (P2 trust).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal


@dataclass
class LVPosition:
    """One position of a (base or supplementary) LV structure."""

    code: str
    text: str
    unit: str
    qty: Decimal | None = None
    price: Decimal | None = None


@dataclass
class LVChangeReport:
    """The delta between base and Nachtrag — three disjoint buckets."""

    added: list[LVPosition] = field(default_factory=list)
    removed: list[LVPosition] = field(default_factory=list)
    changed: list[tuple[LVPosition, LVPosition]] = field(default_factory=list)  # (base, nachtrag)

    @property
    def has_changes(self) -> bool:
        return bool(self.added or self.removed or self.changed)


def diff_lv(base: list[LVPosition], nachtrag: list[LVPosition]) -> LVChangeReport:
    """Compute added / removed / changed positions (keyed by GAEB code)."""
    base_by_code = {p.code: p for p in base}
    nach_by_code = {p.code: p for p in nachtrag}
    report = LVChangeReport()

    for code, nach_pos in nach_by_code.items():
        base_pos = base_by_code.get(code)
        if base_pos is None:
            report.added.append(nach_pos)
        elif _signature(base_pos) != _signature(nach_pos):
            report.changed.append((base_pos, nach_pos))

    for code, base_pos in base_by_code.items():
        if code not in nach_by_code:
            report.removed.append(base_pos)
    return report


def _signature(p: LVPosition) -> tuple:
    return (p.text, p.unit, p.qty, p.price)


__all__ = ["LVChangeReport", "LVPosition", "diff_lv"]
