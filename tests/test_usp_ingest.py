"""USP eProcurement ingestion tests (mocked, no network).

Fixtures under ``tests/fixtures/usp/`` are invented and only follow the
structure of the listing API and of ``/public/tender-detail``. All transport is httpx.MockTransport.

The one ``live``-marked smoke test is skipped unless ``CERTUS_USP_LIVE=1``::

    CERTUS_USP_LIVE=1 python -m pytest tests/test_usp_ingest.py -q -k live
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from core.data_ingestion import usp_ingest
from core.data_ingestion.usp_ingest import (
    USER_AGENT,
    content_hash,
    ingest_usp_notices,
    parse_detail_html,
    parse_listing_entry,
    parse_listing_json,
)
from db.models.enums import NoticeSource

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "usp"


async def _instant_sleep(_seconds: float) -> None:
    return None


def _tender_row(object_id: str = "aaa-111", **overrides: object) -> list:
    row = [
        'Sanierung Widmungsgasse — H0: "Objekt West"',
        "Stadt Musterstadt - Wohnbau",
        "2026-09-08",
        "2026-10-15",
        object_id,
        False,
        None,
        None,
    ]
    for idx, value in overrides.items():
        row[int(idx.removeprefix("row"))] = value
    return row


def _notice_row(object_id: str = "bbb-222", **overrides: object) -> list:
    row = [
        "Zuschlag — Generalsanierung Volksschule",
        "Magistrat Musterstadt",
        "2026-09-05",
        None,
        object_id,
        True,
        "2026-08-20",
        "2026-07-30",
    ]
    for idx, value in overrides.items():
        row[int(idx.removeprefix("row"))] = value
    return row


def _payload(*rows: list) -> dict:
    return {
        "recordsFiltered": len(rows),
        "recordsTotal": len(rows),
        "data": list(rows),
    }


def _run_ingest(handler, **kwargs) -> tuple[list, httpx.MockTransport]:
    transport = httpx.MockTransport(handler)

    async def _go() -> list:
        async with httpx.AsyncClient(
            transport=transport, headers={"User-Agent": USER_AGENT}
        ) as client:
            return await ingest_usp_notices(client=client, **kwargs)

    return asyncio.run(_go()), transport


def _listing_handler(payload: dict, *, robots: int | str = 404, calls: list | None = None):
    """Handler serving robots.txt + one listing page, recording every request."""

    def handle(request: httpx.Request) -> httpx.Response:
        if calls is not None:
            calls.append(request)
        path = request.url.path
        if path.endswith("/robots.txt"):
            if robots == 404:
                return httpx.Response(404, text="not found")
            return httpx.Response(int(robots), text="")
        if path.endswith("/public/api/tenderlist"):
            return httpx.Response(200, json=payload)
        if path.endswith("/public/tender-detail"):
            html = (FIXTURES / "usp_detail_tender.html").read_text(encoding="utf-8")
            return httpx.Response(200, text=html)
        return httpx.Response(404, text="unexpected path " + path)

    return handle


# ---------------------------------------------------------------------------
# Listing parsing
# ---------------------------------------------------------------------------


def test_parse_listing_entry_tender_row() -> None:
    notice = parse_listing_entry(_tender_row(), page=2)
    assert notice is not None
    assert notice.notice_id == "usp:aaa-111"
    assert notice.source == NoticeSource.USP
    assert notice.country == "AT"
    assert notice.title == 'Sanierung Widmungsgasse — H0: "Objekt West"'
    assert notice.contracting_authority is not None
    assert notice.contracting_authority.name == "Stadt Musterstadt - Wohnbau"
    assert notice.publication_date == datetime(2026, 9, 8, tzinfo=UTC)
    assert notice.deadline == datetime(2026, 10, 15, tzinfo=UTC)
    assert notice.source_url == usp_ingest.USP_TENDER_DETAIL_URL + "?object=aaa-111"
    assert notice.raw_xml is not None
    assert notice.raw_xml["page"] == 2
    assert notice.raw_xml["is_notice"] is False
    assert len(notice.raw_xml["usp_content_hash"]) == 64
    assert notice.is_construction is False  # CPV lives on the detail page


def test_parse_listing_entry_notice_row() -> None:
    notice = parse_listing_entry(_notice_row())
    assert notice is not None
    assert notice.source_url == usp_ingest.USP_NOTICE_DETAIL_URL + "?object=bbb-222"
    # Offer deadline comes from row[6] for notices (row[3] is null there)
    assert notice.deadline == datetime(2026, 8, 20, tzinfo=UTC)
    assert notice.publication_date == datetime(2026, 9, 5, tzinfo=UTC)
    assert notice.raw_xml is not None
    assert notice.raw_xml["participation_deadline"] == "2026-07-30"


def test_parse_listing_entry_skips_rows_without_title_or_id() -> None:
    assert parse_listing_entry(_tender_row(row0=None)) is None
    assert parse_listing_entry(_tender_row(row4=None)) is None
    assert parse_listing_entry(["too", "short"]) is None


def test_parse_listing_json_dedups_within_payload() -> None:
    payload = _payload(_tender_row("dup-1"), _tender_row("dup-1"), _tender_row("dup-2"))
    notices = parse_listing_json(payload, page=1)
    assert [n.notice_id for n in notices] == ["usp:dup-1", "usp:dup-2"]


def test_content_hash_stable_and_distinct() -> None:
    a = content_hash("T", "O", "2026-09-08", "id-1")
    assert a == content_hash("T", "O", "2026-09-08", "id-1")
    assert a != content_hash("T", "O", "2026-09-08", "id-2")


# ---------------------------------------------------------------------------
# Detail-page HTML parsing (invented fixture)
# ---------------------------------------------------------------------------


def test_parse_detail_html_full_fixture() -> None:
    html = (FIXTURES / "usp_detail_tender.html").read_text(encoding="utf-8")
    detail = parse_detail_html(html)
    assert detail.cpv_codes[:3] == ["45211100", "45453100", "45321000"]
    assert len(detail.cpv_codes) >= 20  # the fixture lists 22 CPV groups
    assert detail.region == "AT13"  # "AT130 / Wien" -> NUTS-2
    assert detail.stammzahl == "9999999999999"


def test_parse_detail_html_minimal_fixture() -> None:
    html = (FIXTURES / "usp_detail_minimal.html").read_text(encoding="utf-8")
    detail = parse_detail_html(html)
    assert detail.cpv_codes == ["45214200"]
    assert detail.region is None
    assert detail.stammzahl is None


def test_parse_detail_html_without_publication_data() -> None:
    detail = parse_detail_html("<html><body><h1>Nichts hier</h1></body></html>")
    assert detail.cpv_codes == []
    assert detail.region is None


def test_parse_detail_html_ignores_other_definition_lists() -> None:
    # A dl without the publication-data class must not leak pairs
    html = (
        "<dl><dt>CPV Hauptteil:</dt><dd>72000000 (IT)</dd></dl>"
        '<dl class="publication-data"><div class="kdd-group">'
        "<dt>Erfüllungsort:</dt><dd>AT130 / Wien</dd></div></dl>"
    )
    detail = parse_detail_html(html)
    assert detail.cpv_codes == []  # first dl is NOT publication-data
    assert detail.region == "AT13"


# ---------------------------------------------------------------------------
# Polite fetching (robots, rate limit, retries, headers)
# ---------------------------------------------------------------------------


def test_ingest_parses_listing_and_sends_polite_user_agent() -> None:
    calls: list[httpx.Request] = []
    payload = _payload(_tender_row("x-1"), _tender_row("x-2"))
    notices, _ = _run_ingest(_listing_handler(payload, robots=404, calls=calls), max_pages=1)

    assert len(notices) == 2
    robots_calls = [c for c in calls if c.url.path.endswith("/robots.txt")]
    assert len(robots_calls) == 1  # robots fetched exactly once, first
    assert calls[0] is robots_calls[0]
    for call in calls:
        assert call.headers["user-agent"] == USER_AGENT
        assert "certustender.example.com" in call.headers["user-agent"]


def test_ingest_robots_disallow_blocks_everything() -> None:
    calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(200, text="User-agent: *\nDisallow: /\n")
        return httpx.Response(200, json=_payload())

    notices, _ = _run_ingest(handle, max_pages=1)
    assert notices == []
    assert len([c for c in calls if c.url.path.endswith("/robots.txt")]) == 1
    assert not [c for c in calls if c.url.path.endswith("/public/api/tenderlist")]


def test_ingest_robots_missing_404_is_allowed() -> None:
    payload = _payload(_tender_row("ok-1"))
    notices, _ = _run_ingest(_listing_handler(payload, robots=404), max_pages=1)
    assert len(notices) == 1


def test_ingest_robots_403_stops_conservatively() -> None:
    calls: list[httpx.Request] = []
    notices, _ = _run_ingest(_listing_handler(_payload(), robots=403, calls=calls), max_pages=1)
    assert notices == []
    assert not [c for c in calls if c.url.path.endswith("/public/api/tenderlist")]


def test_ingest_stops_immediately_on_429() -> None:
    api_calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        api_calls.append(request)
        return httpx.Response(429, text="slow down")

    notices, _ = _run_ingest(handle, max_pages=3)
    assert notices == []
    assert len(api_calls) == 1  # no retry after 429 — full polite stop


def test_ingest_retries_5xx_then_recovers(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usp_ingest, "_sleep", _instant_sleep)
    calls: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, text="try again")
        return httpx.Response(200, json=_payload(_tender_row("after-5xx")))

    notices, _ = _run_ingest(handle, max_pages=1)
    assert len(calls) == 2
    assert [n.notice_id for n in notices] == ["usp:after-5xx"]


def test_ingest_gives_up_after_max_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(usp_ingest, "_sleep", _instant_sleep)
    calls: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        calls.append(1)
        return httpx.Response(503, text="down")

    notices, _ = _run_ingest(handle, max_pages=1)
    assert notices == []
    assert len(calls) == 1 + usp_ingest.MAX_RETRIES  # initial + 2 retries


def test_ingest_observes_minimum_delay_between_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    recorded: list[float] = []

    async def _record_sleep(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr(usp_ingest, "_sleep", _record_sleep)
    monkeypatch.setattr(usp_ingest, "_min_delay", lambda: 5.0)
    page1 = _payload(_tender_row("p1-1"))
    page2 = _payload(_tender_row("p2-1"))

    state = {"page": 0}

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        state["page"] += 1
        return httpx.Response(200, json=page1 if state["page"] == 1 else page2)

    notices, _ = _run_ingest(handle, max_pages=2)
    assert len(notices) == 2
    # Second listing request waited the full politeness floor. The engine
    # sleeps `min_delay - elapsed_since_previous_request`, so the requested
    # wait is the floor minus a few ms of measured clock time — assert the
    # floor within clock-granularity tolerance (a real regression such as a
    # dropped or quartered delay still fails). Tolerance is 50ms: under a
    # loaded 2-core runner the clock can measure >10ms of elapsed time, which
    # would make a 10ms bound flake while still passing any real delay loss.
    assert recorded and recorded[0] >= 5.0 - 5e-2


def test_ingest_recency_filter_sets_fromdate() -> None:
    listing_calls: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        listing_calls.append(request)
        return httpx.Response(200, json=_payload())

    _run_ingest(handle, max_pages=1, recency_days=30)
    assert len(listing_calls) == 1
    query = dict(
        pair.split("=", 1) for pair in str(listing_calls[0].url).split("?", 1)[1].split("&")
    )
    assert query["orderColumn"] == "2"  # "Veröffentlicht am", newest first
    assert query["orderDir"] == "desc"
    assert query["length"] == "25"
    assert "fromdate" in query  # fresh edge, not the 170k archive


def test_ingest_details_enriches_cpv() -> None:
    payload = _payload(_tender_row("cpv-1"))

    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/robots.txt"):
            return httpx.Response(404, text="")
        if request.url.path.endswith("/public/tender-detail"):
            html = (FIXTURES / "usp_detail_tender.html").read_text(encoding="utf-8")
            return httpx.Response(200, text=html)
        return httpx.Response(200, json=payload)

    notices, _ = _run_ingest(handle, max_pages=1, fetch_details=True)
    assert len(notices) == 1
    assert "45211100" in notices[0].cpv_codes  # construction CPV from the detail page
    assert notices[0].raw_xml is not None
    assert notices[0].raw_xml["region"] == "AT13"
    assert notices[0].contracting_authority is not None
    assert notices[0].contracting_authority.identifier == "9999999999999"


def test_ingest_rejects_non_at_country() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request should be made for non-Austrian countries")

    notices, _ = _run_ingest(handle, country="DE", max_pages=1)
    assert notices == []


def test_listing_api_fixture_is_parseable() -> None:
    """The committed REAL captured payload parses into typed notices."""
    payload = json.loads((FIXTURES / "usp_listing_api_page1.json").read_text(encoding="utf-8"))
    notices = parse_listing_json(payload, page=1)
    assert len(notices) == 5
    assert all(n.source == NoticeSource.USP for n in notices)
    assert all(n.publication_date is not None for n in notices)
    assert notices[0].estimated_value is None  # listing carries no values


# ---------------------------------------------------------------------------
# Scheduler wiring
# ---------------------------------------------------------------------------


def test_scheduler_once_persists_usp_notices(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from sqlalchemy import select

    import db.models  # noqa: F401  # register all tables on Base.metadata
    from core.data_ingestion import scheduler
    from core.data_ingestion.models import TenderNotice as IngestionNotice
    from db.base import Base
    from db.engine import create_engine
    from db.models import TenderNotice as TenderNoticeRow
    from db.models.enums import NoticeSource

    url = "sqlite+aiosqlite:///" + str(tmp_path / "scheduler_usp.db").replace("\\", "/")
    engine = create_engine(url)

    async def _create_tables() -> None:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

    asyncio.run(_create_tables())

    usp_calls: dict = {}

    async def fake_search_notices(client, **kwargs):  # type: ignore[no-untyped-def]
        return [
            IngestionNotice(
                notice_id="ted-1",
                source=NoticeSource.TED,
                source_url="https://ted.europa.eu/x",
                title="TED Antrag",
            )
        ]

    async def fake_ingest_usp(**kwargs):  # type: ignore[no-untyped-def]
        usp_calls.update(kwargs)
        return [
            IngestionNotice(
                notice_id="usp:abc",
                source=NoticeSource.USP,
                source_url="https://ausschreibungen.usp.gv.at/x",
                title="USP Antrag",
            )
        ]

    monkeypatch.setattr(scheduler, "search_notices", fake_search_notices)
    monkeypatch.setattr(scheduler, "ingest_usp_notices", fake_ingest_usp)

    rc = scheduler.main(["--once", "--no-awards", "--usp-details", "--database-url", str(url)])
    assert rc == 0
    assert usp_calls == {"max_pages": 5, "fetch_details": True}

    async def _rows() -> list[str]:
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
        async with factory() as session:
            result = await session.execute(select(TenderNoticeRow.notice_id))
            return sorted(row[0] for row in result.all())

    assert asyncio.run(_rows()) == ["ted-1", "usp:abc"]
    asyncio.run(engine.dispose())


# ---------------------------------------------------------------------------
# Optional live smoke test (skipped unless CERTUS_USP_LIVE=1)
# ---------------------------------------------------------------------------


@pytest.mark.live
@pytest.mark.skipif(
    not os.environ.get("CERTUS_USP_LIVE"),
    reason="one polite live fetch — opt in with CERTUS_USP_LIVE=1",
)
def test_live_usp_smoke() -> None:
    """One REAL polite fetch against ausschreibungen.usp.gv.at.

    Run manually:  CERTUS_USP_LIVE=1 python -m pytest tests/test_usp_ingest.py
    -q -k live   (robots.txt + 1 listing page at the >=5s politeness delay).
    """
    notices = asyncio.run(ingest_usp_notices(max_pages=1, recency_days=30))
    assert isinstance(notices, list)
    assert notices, "live USP listing should return recent notices"
    assert all(n.source == NoticeSource.USP for n in notices)
    assert all(str(n.notice_id).startswith("usp:") for n in notices)


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
