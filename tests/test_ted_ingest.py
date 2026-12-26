"""Phase 4 TED API v3 ingestion tests (mocked, no network).

Mirrors the real v3 response shape: POST search returning a flat
``{"notices": [...]}`` array with language-keyed text fields and ISO-3
country codes (verified live 2026-08-08).
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from core.data_ingestion.ted_ingest import (
    parse_notice,
    search_notices,
)
from db.models.enums import NoticeSource


def _construction_result(pubnum: str = "2026-00123", **overrides: object) -> dict:
    notice = {
        "publication-number": pubnum,
        "notice-title": {"deu": ["Straßenbau Wien — Sanierung Gürtel"]},
        "description-glo": {"deu": ["Sanierung des Gürtel-Abschnitts."]},
        "classification-cpv": ["45233120"],
        "estimated-value-proc": {"value": "1200000.00", "currency": "EUR"},
        "deadline": "2026-08-15",
        "publication-date": "2026-07-01+02:00",
        "buyer-name": {"deu": ["Stadt Wien"]},
        "buyer-identifier": {"deu": ["AT-123"]},
        "buyer-country": ["AUT"],
        "procedure-type": "1",
        "links": {"xml": {"MUL": "https://ted.europa.eu/en/notice/2026-00123/xml"}},
    }
    notice.update({k.replace("_", "-"): v for k, v in overrides.items()})
    return notice


def _payload(*notices: dict) -> dict:
    return {"notices": list(notices), "totalNoticeCount": len(notices), "timedOut": False}


def test_parse_notice_construction_at() -> None:
    notice = parse_notice(_construction_result(), page=1)
    assert notice is not None
    assert notice.notice_id == "2026-00123"
    assert notice.source == NoticeSource.TED
    assert notice.country == "AT"
    assert notice.cpv_codes == ["45233120"]
    assert notice.estimated_value is not None
    assert float(notice.estimated_value) == 1200000.00
    assert notice.currency == "EUR"
    assert notice.contracting_authority is not None
    assert notice.contracting_authority.name == "Stadt Wien"
    assert notice.title == "Straßenbau Wien — Sanierung Gürtel"
    assert notice.source_url == "https://ted.europa.eu/en/notice/2026-00123/xml"


def test_parse_notice_skips_non_construction_cpv() -> None:
    # CPV 72xxxxxx (IT) is not construction -> skipped
    assert parse_notice(_construction_result(classification_cpv=["72000000"]), page=1) is None


def test_parse_notice_skips_non_at_country() -> None:
    assert parse_notice(_construction_result(buyer_country=["DEU"]), page=1) is None


def test_parse_notice_skips_missing_title() -> None:
    assert parse_notice(_construction_result(notice_title=None), page=1) is None


def test_threshold_classification_eu_vs_national() -> None:
    eu = parse_notice(
        _construction_result(estimated_value_proc={"value": "6000000.00", "currency": "EUR"}),
        page=1,
    )
    assert eu is not None and eu.threshold_type.value == "EU"
    nat = parse_notice(
        _construction_result(estimated_value_proc={"value": "100000.00", "currency": "EUR"}),
        page=1,
    )
    assert nat is not None and nat.threshold_type.value == "national"


def _run_search(handler, **kwargs) -> list:
    """Run search_notices against a MockTransport inside asyncio.run."""

    async def _go() -> list:
        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            return await search_notices(client, max_pages=5, **kwargs)

    return asyncio.run(_go())


def test_search_notices_rejects_non_iso3_country() -> None:
    """ISO-2 non-Austrian country codes are rejected (TED 400s on 'DE')."""

    async def _go() -> list:
        transport = httpx.MockTransport(lambda r: httpx.Response(200, json=_payload()))
        async with httpx.AsyncClient(transport=transport) as client:
            return await search_notices(client, country="DE")

    with pytest.raises(ValueError):
        asyncio.run(_go())


def test_search_notices_server_side_country_clause() -> None:
    """Default AT -> server-side ISO-3 AUT clause (API rejects ISO-2)."""

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        assert "buyer-country=AUT" in body["query"]
        return httpx.Response(200, json=_payload())

    _run_search(handler)


def test_search_notices_adds_recency_filter() -> None:
    """recency_days adds a publication-date clause so data is fresh."""

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        assert "publication-date>=today(-365)" in body["query"]
        return httpx.Response(
            200,
            json=_payload(_construction_result(pubnum="2026-00042")),
        )

    _run_search(handler)


def test_search_notices_recency_disabled_with_none() -> None:
    """recency_days=None -> no date *filter* clause; sort clause always present.

    The always-on ``SORT BY publication-date DESC`` (newest-first, added 2026-08-09
    after live verification that TED defaults to oldest-first) legitimately contains
    the field name, so we assert on the filter signature, not the bare field name.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        body = json.loads(request.content)
        assert "publication-date>=" not in body["query"]
        assert "today(" not in body["query"]
        assert "SORT BY publication-date DESC" in body["query"]
        return httpx.Response(200, json=_payload())

    assert _run_search(handler, recency_days=None) == []


def test_search_notices_parses_and_paginates() -> None:
    """One page of 2 results, total=2 -> exactly one request, no extra page."""
    requested_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        import json

        requested_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json=_payload(
                _construction_result(pubnum="2026-00001"),
                _construction_result(pubnum="2026-00002"),
            ),
        )

    notices = _run_search(handler)

    assert len(notices) == 2
    assert len(requested_bodies) == 1
    body = requested_bodies[0]
    assert "classification-cpv=45*" in body["query"]
    assert "buyer-country=AUT" in body["query"]
    assert "buyer-country" in body["fields"]


def test_search_notices_stops_on_empty_results() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"notices": [], "totalNoticeCount": 0})

    notices = _run_search(handler)
    assert notices == []


def test_search_notices_polite_on_429() -> None:
    """Rate-limited -> stop gracefully instead of raising."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"message": "too many requests"})

    notices = _run_search(handler)
    assert notices == []


def test_search_notices_skips_non_at_results_client_side() -> None:
    """Server returns mixed countries; the client filters to Austria."""
    mixed = _payload(
        _construction_result(pubnum="2026-00001"),
        _construction_result(pubnum="2026-00002", buyer_country=["DEU"]),
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=mixed)

    notices = _run_search(handler)
    assert len(notices) == 1
    assert notices[0].notice_id == "2026-00001"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])
