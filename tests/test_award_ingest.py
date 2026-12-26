"""Phase OSINT: TED contract-award ingestion tests (mocked, no network).

Mirrors the live-verified v3 CAN response shape (2026-08-09):
``notice-type=can-standard`` results with ``winner-name`` language-keyed,
``total-value`` as a bare number, ``place-of-performance-subdiv-proc`` NUTS-3.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

import db.models  # noqa: F401
from core.data_ingestion.award_ingest import (
    BACKFILL_OVERLAP_DAYS,
    BACKFILL_RECENCY_DAYS,
    AwardNotice,
    _backfill_window,
    backfill_awards,
    get_award_watermark,
    parse_award,
    persist_awards,
    search_awards,
)
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import AwardRecord, Entity, EntityAlias
from db.models.enums import AwardSource, EntityType


@pytest.fixture
async def engine() -> AsyncEngine:
    engine = create_memory_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest.fixture
async def factory(engine: AsyncEngine):
    return session_factory(engine)


def _can_result(pubnum: str = "000001-2024", **overrides: object) -> dict:
    result = {
        "title-proc": {"deu": ["Generalsanierung Volksschule Musterstadt"]},
        "notice-title": {"deu": ["Generalsanierung Volksschule"]},
        "notice-type": "can-standard",
        "publication-number": pubnum,
        "publication-date": "2024-08-08+02:00",
        "classification-cpv": ["45262670"],
        "buyer-name": {"deu": ["Magistrat Musterstadt - Hochbau"]},
        "buyer-identifier": {"deu": ["9999999999991"]},
        "buyer-country": ["AUT"],
        "total-value": 100200.5,
        "total-value-cur": ["EUR"],
        "winner-name": {"deu": ["Metallbau Selvinor GmbH"]},
        "winner-identifier": ["9999999999992"],
        "winner-country": ["AUT"],
        "procedure-type": "open",
        "contract-conclusion-date": "2024-07-30",
        "place-of-performance-subdiv-proc": ["AT130"],
        "links": {"xml": {"MUL": f"https://ted.europa.eu/en/notice/{pubnum}/xml"}},
    }
    result.update({k.replace("_", "-"): v for k, v in overrides.items()})
    return result


def _can_old(pubnum: str, days_ago: int) -> dict:
    """A CAN whose conclusion (persisted award date) is ``days_ago`` old."""
    pub = (date.today() - timedelta(days=days_ago - 9)).isoformat()
    conclusion = (date.today() - timedelta(days=days_ago)).isoformat()
    return _can_result(
        pubnum,
        publication_date=f"{pub}+02:00",
        contract_conclusion_date=conclusion,
    )


def _payload(*notices: dict) -> dict:
    return {"notices": list(notices), "totalNoticeCount": len(notices)}


class TestParseAward:
    def test_parse_can_construction_at(self) -> None:
        award = parse_award(_can_result(), page=1)
        assert award is not None
        assert award.notice_id == "000001-2024"
        assert award.winner_name == "Metallbau Selvinor GmbH"
        assert award.award_value == Decimal("100200.50")
        assert award.currency == "EUR"
        assert award.award_date == date(2024, 7, 30)  # conclusion date preferred
        assert award.region == "AT13"  # NUTS-3 AT130 normalized to NUTS-2
        assert award.authority_name == "Magistrat Musterstadt - Hochbau"
        assert award.cpv_codes == ["45262670"]
        assert award.source_url == "https://ted.europa.eu/en/notice/000001-2024/xml"

    def test_parse_skips_non_construction(self) -> None:
        assert parse_award(_can_result(classification_cpv=["50100000"]), page=1) is None

    def test_parse_skips_no_winner(self) -> None:
        assert parse_award(_can_result(winner_name=None), page=1) is None

    def test_parse_skips_non_austrian_winner(self) -> None:
        assert parse_award(_can_result(winner_country=["DEU"]), page=1) is None

    def test_parse_falls_back_to_publication_date(self) -> None:
        award = parse_award(
            _can_result(contract_conclusion_date=None, winner_decision_date=None),
            page=1,
        )
        assert award is not None
        assert award.award_date == date(2024, 8, 8)


class TestSearchAwards:
    async def test_query_requests_newest_first(self) -> None:
        # Regression: TED returns OLDEST-first by default; a bounded run must
        # request newest-first or it ingests the stale edge of the window
        # (silent data-quality bug: 0 active profiles, 0-value market stats).
        seen_queries: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_queries.append(body["query"])
            return httpx.Response(200, json=_payload(_can_result("1")))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            await search_awards(client, max_pages=1)
        assert seen_queries, "expected at least one request"
        assert "SORT BY publication-date DESC" in seen_queries[0]
        assert "publication-date>=today(-730)" in seen_queries[0]

    async def test_pagination_and_stop(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            page = body["page"]
            # Regression guard: the freshness fix must stay in the query.
            assert "SORT BY publication-date DESC" in body["query"]
            if page == 1:
                # Full page of 10 (TED caps at ~10/page).
                return httpx.Response(
                    200, json=_payload(*(_can_result(str(i)) for i in range(1, 11)))
                )
            if page == 2:
                # Short page -> last page, loop stops.
                return httpx.Response(200, json=_payload(_can_result("11")))
            return httpx.Response(200, json=_payload())

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            awards = await search_awards(client, max_pages=10)
        assert len(awards) == 11
        assert awards[0].notice_id == "1"
        assert awards[10].notice_id == "11"

    async def test_rate_limit_stops_gracefully(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"message": "slow down"})

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            awards = await search_awards(client, max_pages=5)
        assert awards == []

    async def test_http_error_propagates(self) -> None:
        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(500, json={})

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await search_awards(client, max_pages=2)


class TestPersistAwards:
    async def test_persist_creates_records_entities_aliases(self, factory) -> None:
        award = parse_award(_can_result(), page=1)
        assert award is not None
        stats = await persist_awards(factory, [award])
        assert stats["awards_inserted"] == 1

        async with factory() as session:
            records = (await session.execute(select(AwardRecord))).scalars().all()
            assert len(records) == 1
            assert records[0].winner_entity_id is not None
            assert records[0].contracting_authority_entity_id is not None
            assert records[0].source == AwardSource.TED
            assert records[0].award_value == Decimal("100200.50")
            assert records[0].region == "AT13"

            entities = (await session.execute(select(Entity))).scalars().all()
            names = {e.canonical_name: e.entity_type for e in entities}
            assert names.get("Metallbau Selvinor GmbH") == EntityType.CONTRACTOR
            assert names.get("Magistrat Musterstadt - Hochbau") == EntityType.AUTHORITY

            aliases = (await session.execute(select(EntityAlias))).scalars().all()
            assert len(aliases) == 2
            assert all(a.entity_id is not None for a in aliases)

    async def test_persist_is_idempotent(self, factory) -> None:
        award = parse_award(_can_result(), page=1)
        assert award is not None
        first = await persist_awards(factory, [award])
        second = await persist_awards(factory, [award])
        assert first["awards_inserted"] == 1
        assert second["awards_inserted"] == 0
        assert second["awards_skipped"] == 1

        async with factory() as session:
            count = len((await session.execute(select(AwardRecord))).scalars().all())
            assert count == 1

    async def test_same_notice_different_winner_not_deduped(self, factory) -> None:
        # Distinct registry identifiers: the two winners are genuinely
        # different companies, so both awards on notice "X" must be kept.
        a1 = parse_award(
            _can_result(
                "X",
                winner_name={"deu": ["Firma A GmbH"]},
                winner_identifier=["ATU11111111"],
            ),
            page=1,
        )
        a2 = parse_award(
            _can_result(
                "X",
                winner_name={"deu": ["Firma B GmbH"]},
                winner_identifier=["ATU22222222"],
            ),
            page=1,
        )
        assert a1 is not None and a2 is not None
        stats = await persist_awards(factory, [a1, a2])
        assert stats["awards_inserted"] == 2

        async with factory() as session:
            records = (await session.execute(select(AwardRecord))).scalars().all()
            assert len(records) == 2
            assert records[0].winner_entity_id != records[1].winner_entity_id

    async def test_same_notice_same_winner_different_identifier_dedupes_to_one(
        self, factory
    ) -> None:
        # Same company spelled differently with DIFFERENT identifiers must
        # still resolve to the same entity by name and dedupe to one award.
        a1 = parse_award(
            _can_result(
                "Y", winner_name={"deu": ["Belgor Bau GmbH"]}, winner_identifier=["ATU99999999"]
            ),
            page=1,
        )
        a2 = parse_award(
            _can_result(
                "Y", winner_name={"deu": ["Belgor Bau GesmbH"]}, winner_identifier=["ATU88888888"]
            ),
            page=1,
        )
        assert a1 is not None and a2 is not None
        stats = await persist_awards(factory, [a1, a2])
        assert stats["awards_inserted"] == 1  # same resolved winner -> deduped

    async def test_duplicate_alias_names_resolve_to_same_entity(self, factory) -> None:
        a1 = parse_award(_can_result("A"), page=1)
        a2 = parse_award(_can_result("B"), page=1)
        assert a1 is not None and a2 is not None
        await persist_awards(factory, [a1, a2])
        async with factory() as session:
            entities = (await session.execute(select(Entity))).scalars().all()
            winner_entities = [e for e in entities if e.entity_type == EntityType.CONTRACTOR]
            assert len(winner_entities) == 1  # same winner -> one entity


class TestAwardNoticeModel:
    def test_defaults(self) -> None:
        award = AwardNotice(
            notice_id="1",
            source_url="https://x",
            tender_title="T",
            winner_name="W",
        )
        assert award.cpv_codes == []
        assert award.currency == "EUR"
        assert award.raw_data == {}


class TestAwardWatermark:
    async def test_watermark_none_when_empty(self, factory) -> None:
        assert await get_award_watermark(factory) is None

    async def test_watermark_is_oldest_in_window_award_date(self, factory) -> None:
        # Both dates inside the backfill window (today - 744 .. today).
        older = parse_award(
            _can_result(
                "1", contract_conclusion_date=(date.today() - timedelta(days=300)).isoformat()
            ),
            page=1,
        )
        newer = parse_award(
            _can_result(
                "2", contract_conclusion_date=(date.today() - timedelta(days=100)).isoformat()
            ),
            page=1,
        )
        assert older is not None and newer is not None
        await persist_awards(factory, [older, newer])
        assert await get_award_watermark(factory) == date.today() - timedelta(days=300)

    async def test_stray_ancient_award_cannot_fake_complete(self, factory) -> None:
        # Regression: a legacy award older than the backfill window must NOT
        # become the watermark (it would make the window math report
        # "complete" instantly and the backfill would never run).
        ancient = parse_award(
            _can_result(
                "1", contract_conclusion_date=(date.today() - timedelta(days=800)).isoformat()
            ),
            page=1,
        )
        recent = parse_award(
            _can_result(
                "2", contract_conclusion_date=(date.today() - timedelta(days=50)).isoformat()
            ),
            page=1,
        )
        assert ancient is not None and recent is not None
        await persist_awards(factory, [ancient, recent])
        # The 800-day-old record is excluded; watermark = the 50-day-old one.
        assert await get_award_watermark(factory) == date.today() - timedelta(days=50)

    async def test_only_ancient_awards_gives_no_watermark(self, factory) -> None:
        ancient = parse_award(
            _can_result(
                "1", contract_conclusion_date=(date.today() - timedelta(days=900)).isoformat()
            ),
            page=1,
        )
        assert ancient is not None
        await persist_awards(factory, [ancient])
        assert await get_award_watermark(factory) is None


class TestBackfillWindow:
    def test_empty_table_full_window(self) -> None:
        # No watermark -> full recency window, nothing to resume from.
        assert _backfill_window(None) == (None, False)

    def test_watermark_older_than_window_is_complete(self) -> None:
        # Oldest award predates the 2-year window -> nothing older remains.
        old = date.today() - timedelta(days=800)
        assert _backfill_window(old) == (None, True)

    def test_watermark_inside_window_bounds_above(self) -> None:
        # Regression (inverted-overlap fix): watermark 100 days back -> upper
        # bound 86 days ago (100 - overlap). The bound sits ABOVE the
        # watermark (watermark + overlap) so records decided just below the
        # watermark but published just above it are re-fetched, not lost.
        wm = date.today() - timedelta(days=100)
        upper, complete = _backfill_window(wm)
        assert complete is False
        assert upper == 100 - BACKFILL_OVERLAP_DAYS

    def test_fresh_watermark_uses_full_window(self) -> None:
        # Watermark within the overlap of today -> bound would be in the
        # future; behave like the fresh-edge pass (no upper bound).
        wm = date.today() - timedelta(days=5)
        assert _backfill_window(wm) == (None, False)

    def test_watermark_at_window_floor_is_complete(self) -> None:
        # Oldest award exactly at the window floor + overlap -> complete.
        floor = date.today() - timedelta(days=BACKFILL_RECENCY_DAYS + BACKFILL_OVERLAP_DAYS)
        assert _backfill_window(floor) == (None, True)


class TestBackfillAwards:
    async def test_backfill_query_bounded_above_watermark_and_advances(self, factory) -> None:
        # Seed one award 100 days back so the watermark exists (fresh edge).
        seed = parse_award(
            _can_result(
                "seed", contract_conclusion_date=(date.today() - timedelta(days=100)).isoformat()
            ),
            page=1,
        )
        assert seed is not None
        await persist_awards(factory, [seed])
        watermark = await get_award_watermark(factory)
        assert watermark == date.today() - timedelta(days=100)

        seen_queries: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_queries.append(body["query"])
            # One older award (300 days back) on page 1 -> short page stops.
            return httpx.Response(200, json=_payload(_can_old("bf-1", 300)))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await backfill_awards(client, factory, max_pages=10)

        assert seen_queries, "expected at least one backfill request"
        query = seen_queries[0]
        # Bounded ABOVE the watermark: 100 - overlap = 86 days ago, newest-first.
        expected_upper = 100 - BACKFILL_OVERLAP_DAYS
        assert f"publication-date<=today(-{expected_upper})" in query
        assert "SORT BY publication-date DESC" in query
        assert "publication-date>=today(-730)" in query

        assert result["fetched"] == 1
        assert result["complete"] is False
        assert result["persisted"]["awards_inserted"] == 1
        # Watermark advanced to the newly ingested (older) award.
        assert await get_award_watermark(factory) == date.today() - timedelta(days=300)

    async def test_backfill_captures_boundary_skew_record(self, factory) -> None:
        # Regression (inverted-overlap fix): a record decided just BELOW the
        # watermark but published just ABOVE it must be fetched. With the old
        # math the bound sat below the watermark and this record was missed
        # forever, leaving a permanent gap at the ingestion frontier.
        seed = parse_award(
            _can_result(
                "seed", contract_conclusion_date=(date.today() - timedelta(days=100)).isoformat()
            ),
            page=1,
        )
        assert seed is not None
        await persist_awards(factory, [seed])

        seen_queries: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_queries.append(body["query"])
            # Awarded 105 days ago (just below the 100-day watermark) but
            # published 96 days ago (just above the watermark date).
            return httpx.Response(200, json=_payload(_can_old("bf-edge", 105)))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await backfill_awards(client, factory, max_pages=10)

        assert len(seen_queries) == 1
        assert f"publication-date<=today(-{100 - BACKFILL_OVERLAP_DAYS})" in seen_queries[0]
        assert result["fetched"] == 1
        assert result["persisted"]["awards_inserted"] == 1
        async with factory() as session:
            count = len((await session.execute(select(AwardRecord))).scalars().all())
            assert count == 2  # seed + boundary record both persisted

    async def test_backfill_empty_table_fetches_full_window(self, factory) -> None:
        seen_queries: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_queries.append(body["query"])
            return httpx.Response(200, json=_payload(_can_old("bf-0", 400)))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await backfill_awards(client, factory, max_pages=5)

        query = seen_queries[0]
        # No watermark yet -> no upper bound, just the window + newest-first.
        assert "publication-date<=today(-" not in query
        assert "SORT BY publication-date DESC" in query
        assert result["fetched"] == 1
        assert result["complete"] is False

    async def test_backfill_complete_without_network(self, factory) -> None:
        # Oldest award at the window floor + overlap -> complete immediately,
        # no request.
        seed = parse_award(
            _can_result(
                "seed",
                contract_conclusion_date=(
                    date.today() - timedelta(days=BACKFILL_RECENCY_DAYS + BACKFILL_OVERLAP_DAYS)
                ).isoformat(),
            ),
            page=1,
        )
        assert seed is not None
        await persist_awards(factory, [seed])

        requested = False

        async def handler(request: httpx.Request) -> httpx.Response:
            nonlocal requested
            requested = True
            return httpx.Response(200, json=_payload(_can_old("bf-x", 400)))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await backfill_awards(client, factory, max_pages=5)

        assert requested is False, "complete backfill must not hit the network"
        assert result["complete"] is True
        assert result["fetched"] == 0

    async def test_backfill_is_resumable_across_runs(self, factory) -> None:
        # First run: seed watermark 100 days back, ingest one award 300 days
        # back. Second run: same handler returns the SAME award -> the query
        # bound moves older (300 - overlap) and the award is deduped.
        seed = parse_award(
            _can_result(
                "seed", contract_conclusion_date=(date.today() - timedelta(days=100)).isoformat()
            ),
            page=1,
        )
        assert seed is not None
        await persist_awards(factory, [seed])

        seen_queries: list[str] = []

        async def handler(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            seen_queries.append(body["query"])
            return httpx.Response(200, json=_payload(_can_old("bf-r", 300)))

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            first = await backfill_awards(client, factory, max_pages=10)
            second = await backfill_awards(client, factory, max_pages=10)

        assert len(seen_queries) == 2
        assert f"publication-date<=today(-{100 - BACKFILL_OVERLAP_DAYS})" in seen_queries[0]
        # Resume: bound derived from the NEW watermark (300 days back).
        assert f"publication-date<=today(-{300 - BACKFILL_OVERLAP_DAYS})" in seen_queries[1]
        assert first["persisted"]["awards_inserted"] == 1
        assert second["persisted"]["awards_inserted"] == 0
        assert second["persisted"]["awards_skipped"] == 1
        assert second["complete"] is False

    async def test_backfill_rate_limit_is_graceful(self, factory) -> None:
        seed = parse_award(
            _can_result(
                "seed", contract_conclusion_date=(date.today() - timedelta(days=100)).isoformat()
            ),
            page=1,
        )
        assert seed is not None
        await persist_awards(factory, [seed])

        async def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(429, json={"message": "slow down"})

        transport = httpx.MockTransport(handler)
        async with httpx.AsyncClient(transport=transport) as client:
            result = await backfill_awards(client, factory, max_pages=5)
        assert result["fetched"] == 0
        assert result["complete"] is False
        assert result["persisted"]["awards_inserted"] == 0
