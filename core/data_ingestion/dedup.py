"""Cross-source deduplication for public tender notices.

The same tender can appear on TED and USP (or be re-published). We key on a
normalized ``(contracting_authority, title, publication_date, estimated_value)``
tuple with fuzzy text normalization. When a match is uncertain we keep both
records and flag them for manual review instead of risking a wrong merge.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal

from core.data_ingestion.models import TenderNotice

_WORD_RE = re.compile(r"[^a-z0-9]+")


def _norm(text: str | None) -> str:
    """Lowercase, strip non-alphanumerics, collapse whitespace."""
    if not text:
        return ""
    return _WORD_RE.sub(" ", text.lower()).strip()


def _norm_date(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.date().isoformat()


def _norm_money(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return str(value.quantize(Decimal("0.01")))


def dedup_key(notice: TenderNotice) -> tuple:
    """Fuzzy dedup key: (authority, title, pub-date, value), all normalized."""
    authority = ""
    if notice.contracting_authority is not None:
        authority = _norm(notice.contracting_authority.name)
    return (
        authority,
        _norm(notice.title),
        _norm_date(notice.publication_date),
        _norm_money(notice.estimated_value),
    )


@dataclass
class DedupResult:
    """Outcome of a dedup pass."""

    kept: list[TenderNotice] = field(default_factory=list)
    merged: list[tuple[TenderNotice, TenderNotice]] = field(
        default_factory=list
    )  # (canonical, duplicate)
    flagged_for_review: list[tuple[TenderNotice, TenderNotice]] = field(
        default_factory=list
    )  # uncertain -> keep both, flag

    @property
    def duplicate_count(self) -> int:
        return len(self.merged)

    @property
    def review_count(self) -> int:
        return len(self.flagged_for_review)


def dedup_notices(notices: Iterable[TenderNotice]) -> DedupResult:
    """Dedupe a batch of notices.

    - Exact key match -> one canonical record, duplicate recorded.
    - Partial match (title+authority agree but date/value missing on one
      side) -> keep BOTH and flag for manual review (never guess).
    - No match -> keep as-is.
    """
    result = DedupResult()
    seen: dict[tuple, TenderNotice] = {}
    for notice in notices:
        key = dedup_key(notice)
        # A duplicate is identified when the canonical record has BOTH the
        # distinguishing fields (date+value) and the new one matches them,
        # or when all four fields match exactly.
        existing = seen.get(key)
        if existing is not None:
            result.merged.append((existing, notice))
            continue

        # Partial-match review: same authority+title but one side missing a
        # date/value -> uncertain. Only flag when the other side is complete.
        if key[0] and key[1]:
            for other_key, other in list(seen.items()):
                if other_key[:2] == key[:2] and other_key != key:
                    both_complete = key[2] and key[3] and other_key[2] and other_key[3]
                    if not both_complete:
                        result.flagged_for_review.append((other, notice))
                    break
        seen[key] = notice
        result.kept.append(notice)
    return result


__all__ = ["DedupResult", "dedup_key", "dedup_notices"]
