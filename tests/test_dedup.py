"""Phase 4 dedup tests: same-notice merge, distinct preservation, review flag."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest

from core.data_ingestion.dedup import dedup_key, dedup_notices
from core.data_ingestion.models import ContractingAuthority, TenderNotice
from db.models.enums import NoticeSource


def _notice(
    notice_id: str,
    *,
    authority: str = "Stadt Wien",
    title: str = "Straßenbau Wien — Sanierung Gürtel",
    pub_date: str = "2026-07-01",
    value: str = "1200000.00",
    source: NoticeSource = NoticeSource.TED,
) -> TenderNotice:
    return TenderNotice(
        notice_id=notice_id,
        source=source,
        source_url=f"https://example.com/{notice_id}",
        title=title,
        cpv_codes=["45233120"],
        country="AT",
        contracting_authority=ContractingAuthority(name=authority, identifier="AT-1"),
        estimated_value=Decimal(value),
        publication_date=(
            datetime.fromisoformat(pub_date).replace(tzinfo=UTC) if pub_date else None
        ),
    )


def test_exact_duplicate_merged() -> None:
    a = _notice("ted-1")
    b = _notice("usp-1", source=NoticeSource.USP)  # same tender, other source
    result = dedup_notices([a, b])
    assert len(result.kept) == 1
    assert result.duplicate_count == 1
    assert result.kept[0].notice_id == "ted-1"  # canonical is the first


def test_distinct_notices_preserved() -> None:
    a = _notice("ted-1", title="Straßenbau Wien")
    b = _notice("ted-2", title="Brückensanierung Graz")
    result = dedup_notices([a, b])
    assert len(result.kept) == 2
    assert result.duplicate_count == 0
    assert result.review_count == 0


def test_same_title_different_value_not_merged() -> None:
    a = _notice("ted-1", value="1200000.00")
    b = _notice("ted-2", value="9999999.00")  # different tender, similar title
    result = dedup_notices([a, b])
    assert len(result.kept) == 2
    assert result.duplicate_count == 0


def test_partial_match_flagged_for_review() -> None:
    """Same authority+title but missing date on one side -> keep both + flag."""
    a = _notice("ted-1", pub_date="2026-07-01", value="1200000.00")
    b = _notice("ted-2", pub_date=None, value="1200000.00")
    result = dedup_notices([a, b])
    assert len(result.kept) == 2
    assert result.duplicate_count == 0
    assert result.review_count == 1


def test_dedup_key_normalizes_whitespace_and_case() -> None:
    a = _notice("ted-1", title="  Straßenbau WIEN — Sanierung Gürtel  ")
    b = _notice("ted-2", title="straßenbau wien - sanierung gürtel")
    assert dedup_key(a)[:2] == dedup_key(b)[:2]


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
