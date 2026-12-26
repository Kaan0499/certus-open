"""TED contract-award (CAN) ingestion for the OSINT intelligence layer.

Pulls Austrian construction contract-award notices (who won, at what value)
from the official EU Tenders Electronic Daily API — the same legal public
source as ``ted_ingest``, filtered to award notices (``notice-type=can-standard``).
No scraping of commercial aggregators.

Live-verified query behavior (2026-08-09): the API returns results
OLDEST-first by default, so a bounded run would ingest the oldest edge of the
recency window. The query appends ``TED_SORT_NEWEST_FIRST``
(``SORT BY publication-date DESC``) so a bounded run pulls the FRESHEST
awards (verified live: page 1 then returns same-week dates).

Backfill mode (``backfill_awards``): the fresh-edge pass only ever sees the
newest ~50 awards. To grow the table toward the full 2-year window, the
backfill walks the SAME window but bounded ABOVE (newest side) by the
watermark plus the overlap margin — the watermark (``get_award_watermark``
= ``MIN(award_date)`` over in-window TED awards, derived from the DB itself,
no extra state table; records older than the window are ignored so a stray
legacy award cannot fake completion). Each run fetches ``max_pages`` of the
records published just below ``watermark + overlap`` days (newest-first
within that band), persists them, and the watermark advances; repeated runs
walk monotonically older until the window is exhausted. The overlap absorbs
publication-vs-decision-date skew — a record decided just below the watermark
is usually published just above it, so the bound must extend past the
watermark or boundary records are lost — and re-fetching the overlap band is
free (dedupe key).

Caveat: the resume walk assumes each pass's NEW band content fits within
``max_pages`` (the overlap band is re-fetched before anything older is
reached; if the overlap band alone held more than ``max_pages`` of records
the watermark would never advance). At current volumes (dozens of Austrian
construction CANs per fortnight vs 20 pages/run) this is a non-issue, but
raise ``max_pages`` if a run ever reports a stagnant watermark.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.data_ingestion.ted_ingest import (
    AUSTRIAN_COUNTRY_CODES,
    CONSTRUCTION_CPV_PREFIX,
    MIN_REQUEST_INTERVAL,
    TED_SEARCH_URL,
    TED_SORT_NEWEST_FIRST,
    _parse_date,
    _pick_text,
)
from core.osint.resolver_pipeline import get_or_create_entity
from db.engine import build_database_url, create_engine, session_factory
from db.models import AwardRecord
from db.models.enums import AwardSource, EntityType

logger = logging.getLogger(__name__)

#: Fields requested for award notices (verified against the live allowlist).
AWARD_REQUESTED_FIELDS = [
    "notice-title",
    "title-proc",
    "notice-type",
    "publication-number",
    "publication-date",
    "classification-cpv",
    "buyer-name",
    "buyer-identifier",
    "buyer-country",
    "total-value",
    "total-value-cur",
    "winner-name",
    "winner-identifier",
    "winner-country",
    "procedure-type",
    "contract-conclusion-date",
    "winner-decision-date",
    "place-of-performance-subdiv-proc",
    "links",
]

#: Default overlap (days) for the backfill upper bound: re-fetch records
#: published up to this long after the watermark so decision-vs-publication
#: date skew can never open a gap. Dedupe makes the overlap free.
BACKFILL_OVERLAP_DAYS = 14

#: Full award-history window for the OSINT layer (2 years).
BACKFILL_RECENCY_DAYS = 730


class AwardNotice(BaseModel):
    """One parsed contract-award notice (ingestion-side model)."""

    notice_id: str = Field(..., description="TED publication number")
    source_url: str
    tender_title: str
    cpv_codes: list[str] = Field(default_factory=list)
    winner_name: str = Field(..., description="winner (first/primary) company name")
    winner_identifier: str | None = None
    authority_name: str | None = None
    authority_identifier: str | None = None
    award_value: Decimal | None = None
    currency: str = "EUR"
    award_date: date | None = None
    publication_date: datetime | None = None
    region: str | None = None
    procedure_type: str | None = None
    raw_data: dict = Field(default_factory=dict)


def _parse_money_flat(value: Any) -> Decimal | None:
    """total-value comes back as a bare number (100200.5)."""
    if value is None:
        return None
    try:
        return Decimal(str(value)).quantize(Decimal("0.01"))
    except (ValueError, ArithmeticError):
        return None


def _parse_date_only(value: Any) -> date | None:
    parsed = _parse_date(value)
    return parsed.date() if parsed else None


def _effective_award_date(award: AwardNotice) -> date:
    """The date actually persisted (fallback: today), for dedupe consistency."""
    return award.award_date or date.today()


def parse_award(result: dict[str, Any], *, page: int) -> AwardNotice | None:
    """Parse one flat TED v3 CAN search result into an AwardNotice (or None).

    Skips records that are not Austrian construction awards or have no winner.
    """
    cpv_codes = result.get("classification-cpv") or []
    if isinstance(cpv_codes, (list, tuple)):
        cpv_codes = [str(c) for c in cpv_codes]
    else:
        cpv_codes = [str(cpv_codes)]
    if not any(c.startswith(CONSTRUCTION_CPV_PREFIX) for c in cpv_codes):
        return None

    countries = result.get("winner-country") or result.get("buyer-country") or []
    if isinstance(countries, str):
        countries = [countries]
    if countries and not any(str(c).upper() in AUSTRIAN_COUNTRY_CODES for c in countries):
        return None  # non-Austrian winner -> skip (belt-and-suspenders)

    winner_name = _pick_text(result.get("winner-name"))
    if not winner_name:
        return None  # a CAN without a winner is not usable

    notice_id = str(result.get("publication-number") or "")
    if not notice_id:
        return None

    title = _pick_text(result.get("title-proc")) or _pick_text(result.get("notice-title"))
    if not title:
        return None

    source_url = ""
    links = result.get("links") or {}
    if isinstance(links, dict) and isinstance(links.get("xml"), dict):
        xml_links = [u for u in links["xml"].values() if isinstance(u, str)]
        if xml_links:
            source_url = xml_links[0]

    winner_identifier = _pick_text(result.get("winner-identifier"))
    authority_name = _pick_text(result.get("buyer-name"))
    authority_identifier = _pick_text(result.get("buyer-identifier"))

    # Award date: prefer the decision/conclusion date, fall back to publication.
    award_date = _parse_date_only(
        result.get("winner-decision-date") or result.get("contract-conclusion-date")
    ) or _parse_date_only(result.get("publication-date"))

    region = _pick_text(result.get("place-of-performance-subdiv-proc"))
    # NUTS-3 comes back 5-char ("AT130"); normalize to the 4-char NUTS-2 prefix
    # for consistency with regional aggregation.
    if region and len(region) >= 5:
        region = region[:4]

    return AwardNotice(
        notice_id=notice_id,
        source_url=source_url or TED_SEARCH_URL,
        tender_title=title,
        cpv_codes=cpv_codes,
        winner_name=winner_name,
        winner_identifier=winner_identifier,
        authority_name=authority_name,
        authority_identifier=authority_identifier,
        award_value=_parse_money_flat(result.get("total-value")),
        currency=_pick_text(result.get("total-value-cur")) or "EUR",
        award_date=award_date,
        publication_date=_parse_date(result.get("publication-date")),
        region=region,
        procedure_type=_pick_text(result.get("procedure-type")),
        raw_data={"page": page, "source": "ted-v3-can"},
    )


async def _fetch_award_pages(
    client: httpx.AsyncClient,
    *,
    query: str,
    max_pages: int,
) -> list[AwardNotice]:
    """Fetch ``max_pages`` pages for ``query`` (2 req/sec ToS), parse awards.

    Stops early on empty pages, short pages (TED caps ~10 results/page), or
    429/403. Other HTTP errors propagate (the caller decides whether they are
    fatal).
    """
    awards: list[AwardNotice] = []
    for page in range(1, max_pages + 1):
        body = {"query": query, "fields": AWARD_REQUESTED_FIELDS, "page": page}
        try:
            response = await client.post(TED_SEARCH_URL, json=body)
            response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code in (403, 429):
                logger.warning(
                    "TED rate-limited/blocked (%s) at page %d; stopping award ingest.",
                    exc.response.status_code,
                    page,
                )
                break
            raise
        payload = response.json()
        results = payload.get("notices") or []
        if not results:
            break
        for result in results:
            award = parse_award(result, page=page)
            if award is not None:
                awards.append(award)
        if len(results) < 10:
            break
        await asyncio.sleep(MIN_REQUEST_INTERVAL)
    return awards


async def search_awards(
    client: httpx.AsyncClient,
    *,
    max_pages: int = 5,
    recency_days: int = 730,
) -> list[AwardNotice]:
    """Fetch Austrian construction contract-award notices (2 req/sec ToS).

    Returns parsed awards, newest-first (``TED_SORT_NEWEST_FIRST``); stops
    early on empty pages or 429/403. This is the FRESH-EDGE pass (the newest
    awards in the window) — see ``backfill_awards`` for the watermark-
    resumable history walk that grows the table toward the full window.
    """
    query = (
        f"notice-type=can-standard AND classification-cpv={CONSTRUCTION_CPV_PREFIX}* "
        f"AND buyer-country=AUT AND publication-date>=today(-{int(recency_days)}) "
        f"{TED_SORT_NEWEST_FIRST}"
    )
    return await _fetch_award_pages(client, query=query, max_pages=max_pages)


async def get_award_watermark(
    factory: async_sessionmaker[AsyncSession],
    *,
    recency_days: int = BACKFILL_RECENCY_DAYS,
    overlap_days: int = BACKFILL_OVERLAP_DAYS,
) -> date | None:
    """Oldest persisted TED award date — the backfill resume watermark.

    ``None`` means no in-window TED awards are stored yet (nothing to resume
    from, so the backfill starts at the fresh edge of the window).

    Only award dates inside the backfill window (``today - (recency +
    overlap)`` .. ``today``) count. A stray/legacy record with an ancient
    award date must NOT become the watermark: it would make the window math
    report "complete" instantly and the backfill would never fill the 2-year
    window.
    """
    floor = date.today() - timedelta(days=recency_days + overlap_days)
    async with factory() as session:
        oldest = await session.scalar(
            select(func.min(AwardRecord.award_date)).where(
                AwardRecord.source == AwardSource.TED,
                AwardRecord.award_date >= floor,
            )
        )
        return oldest


def _backfill_window(
    watermark: date | None,
    *,
    recency_days: int = BACKFILL_RECENCY_DAYS,
    overlap_days: int = BACKFILL_OVERLAP_DAYS,
) -> tuple[int | None, bool]:
    """Upper publication-date bound (in ``today(-N)`` days) + completion flag.

    Returns ``(upper_bound_days, complete)``:

    - watermark is None (empty table) -> ``(None, False)``: full recency
      window, nothing to resume from;
    - watermark inside the window -> ``(N, False)``: fetch records published
      up to ``N`` days ago, newest-first;
    - watermark older than the window -> ``(None, True)``: nothing older
      remains, backfill is complete.
    """
    if watermark is None:
        return None, False
    # Bound ABOVE the watermark (watermark + overlap): a record decided just
    # below the watermark is typically published just ABOVE it (decision
    # precedes publication), so the upper bound must include that skew band
    # or boundary records are lost forever. Re-fetching the overlap band is
    # free (dedupe key).
    n = (date.today() - watermark).days - overlap_days
    if n >= recency_days:
        return None, True
    if n <= 0:
        # Watermark is very recent (fresh edge): the whole window is below
        # the bound — behave like the fresh-edge pass.
        return None, False
    return n, False


def _backfill_query(
    *,
    upper_bound_days: int | None,
    recency_days: int = BACKFILL_RECENCY_DAYS,
) -> str:
    """TED query for one backfill band: the window bounded above by the
    watermark plus the overlap margin (``publication-date<=today(-N)``),
    newest-first so each run ingests the records just below the bound and the
    frontier moves monotonically older."""
    base = (
        f"notice-type=can-standard AND classification-cpv={CONSTRUCTION_CPV_PREFIX}* "
        f"AND buyer-country=AUT AND publication-date>=today(-{int(recency_days)})"
    )
    if upper_bound_days is not None:
        base += f" AND publication-date<=today(-{int(upper_bound_days)})"
    return f"{base} {TED_SORT_NEWEST_FIRST}"


async def backfill_awards(
    client: httpx.AsyncClient,
    factory: async_sessionmaker[AsyncSession],
    *,
    max_pages: int = 20,
    recency_days: int = BACKFILL_RECENCY_DAYS,
    overlap_days: int = BACKFILL_OVERLAP_DAYS,
) -> dict:
    """One bounded backfill pass over the TED award-history window.

    Resumable via the watermark (oldest persisted TED award date): each run
    fetches up to ``max_pages`` of the records published just below the
    watermark band edge (``watermark + overlap``), persists them, and the
    watermark advances — so repeated runs walk from the fresh edge down to
    the full 2-year window. ``complete`` is True once the watermark predates
    the window (nothing older remains). The overlap band is re-fetched every
    run before anything older is reached, so it must fit within ``max_pages``
    (see the module docstring caveat).

    Graceful: 429/403/network failures stop the pass and are reported, never
    raised.
    """
    watermark = await get_award_watermark(
        factory, recency_days=recency_days, overlap_days=overlap_days
    )
    upper_bound, complete = _backfill_window(
        watermark, recency_days=recency_days, overlap_days=overlap_days
    )
    if complete:
        logger.info(
            "award backfill complete (watermark %s older than the %d-day window)",
            watermark,
            recency_days,
        )
        return {
            "watermark": str(watermark) if watermark else None,
            "complete": True,
            "fetched": 0,
            "persisted": {
                "awards_inserted": 0,
                "awards_skipped": 0,
                "aliases_created": 0,
                "errors": 0,
            },
        }

    query = _backfill_query(upper_bound_days=upper_bound, recency_days=recency_days)
    awards = await _fetch_award_pages(client, query=query, max_pages=max_pages)
    persisted = await persist_awards(factory, awards)
    new_watermark = await get_award_watermark(
        factory, recency_days=recency_days, overlap_days=overlap_days
    )
    return {
        "watermark": str(new_watermark) if new_watermark else None,
        "complete": False,
        "fetched": len(awards),
        "persisted": persisted,
    }


async def persist_awards(
    factory: async_sessionmaker[AsyncSession],
    awards: list[AwardNotice],
) -> dict:
    """Persist parsed awards + entity aliases. Idempotent (dedupe on
    notice_id + winner_entity_id + award_date). Returns counts."""
    stats = {"awards_inserted": 0, "awards_skipped": 0, "aliases_created": 0, "errors": 0}
    async with factory() as session:
        # Existing award keys, same shape as the dedupe key below:
        # (notice_id, str(winner_entity_id), str(award_date)).
        existing = await session.execute(
            select(
                AwardRecord.notice_id,
                AwardRecord.winner_entity_id,
                AwardRecord.award_date,
            )
        )
        seen: set[tuple] = {
            (
                notice_id,
                str(winner_entity_id) if winner_entity_id is not None else None,
                str(award_date) if award_date is not None else "",
            )
            for notice_id, winner_entity_id, award_date in existing.all()
        }

        for award in awards:
            winner, _ = await get_or_create_entity(
                session,
                award.winner_name,
                source="TED",
                source_record_id=award.winner_identifier,
                entity_type=EntityType.CONTRACTOR,
            )
            stats["aliases_created"] += 1

            authority = None
            if award.authority_name:
                authority, _ = await get_or_create_entity(
                    session,
                    award.authority_name,
                    source="TED",
                    source_record_id=award.authority_identifier,
                    entity_type=EntityType.AUTHORITY,
                )
                stats["aliases_created"] += 1

            winner_id = str(winner.id) if winner is not None else None
            effective_date = _effective_award_date(award)
            dedupe_key = (
                award.notice_id,
                winner_id,
                str(effective_date),
            )
            if dedupe_key in seen:
                stats["awards_skipped"] += 1
                continue
            seen.add(dedupe_key)

            row = AwardRecord(
                notice_id=award.notice_id,
                tender_title=award.tender_title,
                cpv_codes=award.cpv_codes,
                contracting_authority_entity_id=(authority.id if authority is not None else None),
                winner_entity_id=winner.id if winner is not None else None,
                award_value=award.award_value,
                currency=award.currency,
                award_date=effective_date,
                region=award.region,
                procedure_type=award.procedure_type,
                source=AwardSource.TED,
                source_url=award.source_url,
                raw_data={
                    **award.raw_data,
                    "winner_name": award.winner_name,
                    "authority_name": award.authority_name,
                    "award_date": str(effective_date),
                },
            )
            session.add(row)
            stats["awards_inserted"] += 1
        try:
            await session.commit()
        except Exception:
            await session.rollback()
            stats["errors"] += 1
            logger.exception("award persist commit failed")
    logger.info("award persist: %s", stats)
    return stats


async def extract_awards_from_notices(
    factory: async_sessionmaker[AsyncSession],
) -> list[AwardNotice]:
    """Parse award data already present in ``tender_notices.award_result``.

    Some notice types carry both the tender and its award result in one
    record; surface those as AwardNotices so nothing is lost. Returns [] when
    no notice has award_result data (the common case).
    """
    from db.models import TenderNotice

    awards: list[AwardNotice] = []
    async with factory() as session:
        result = await session.execute(
            select(TenderNotice).where(TenderNotice.award_result.is_not(None))
        )
        for notice in result.scalars().all():
            award_result = notice.award_result or {}
            value = award_result.get("total_value") or award_result.get("value")
            winner = award_result.get("winner_name")
            if not winner:
                # Without a winner there is no award; skip.
                continue
            try:
                parsed_value = (
                    Decimal(str(value)).quantize(Decimal("0.01")) if value is not None else None
                )
            except (ValueError, ArithmeticError):
                parsed_value = None
            awards.append(
                AwardNotice(
                    notice_id=notice.notice_id,
                    source_url=notice.source_url,
                    tender_title=notice.title,
                    cpv_codes=list(notice.cpv_codes or []),
                    winner_name=str(winner),
                    award_value=parsed_value,
                    currency="EUR",
                    award_date=(
                        notice.publication_date.date() if notice.publication_date else None
                    ),
                    publication_date=notice.publication_date,
                    authority_name=(
                        notice.contracting_authority.get("name")
                        if notice.contracting_authority
                        else None
                    ),
                    region=None,
                    raw_data={"source": "tender_notices.award_result"},
                )
            )
    return awards


async def run_award_ingest(
    *,
    database_url: str | None = None,
    max_pages: int = 5,
) -> dict:
    """One award-ingestion pass: TED CANs + tender_notice award_results.

    Graceful: network errors are logged and reported, never crash.
    """
    engine = create_engine(database_url or build_database_url())
    factory = session_factory(engine)
    summary: dict = {"fetched": 0, "persisted": {}, "extracted_from_notices": 0, "error": None}
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            awards = await search_awards(client, max_pages=max_pages)
        summary["fetched"] = len(awards)
    except httpx.HTTPError as exc:
        logger.error("TED award ingest failed - public source unreachable: %s", exc)
        summary["error"] = f"TED unreachable: {exc}"
        awards = []

    from_notices = await extract_awards_from_notices(factory)
    summary["extracted_from_notices"] = len(from_notices)

    persisted = await persist_awards(factory, [*awards, *from_notices])
    summary["persisted"] = persisted
    await engine.dispose()
    return summary


async def run_award_backfill(
    *,
    database_url: str | None = None,
    max_pages: int = 20,
    recency_days: int = BACKFILL_RECENCY_DAYS,
    overlap_days: int = BACKFILL_OVERLAP_DAYS,
) -> dict:
    """One bounded, resumable award-history backfill pass.

    Grows the award table from the fresh edge toward the full 2-year window:
    each run advances the watermark (oldest persisted TED award date), so
    repeated runs — daily or via cron — progressively cover the whole window
    without re-fetching the fresh edge. ``complete`` True means done.

    Graceful: network errors are logged and reported, never crash. Non-HTTP
    errors (e.g. a persist failure) propagate to the caller — the scheduler
    treats them as a reported, non-fatal award failure.
    """
    engine = create_engine(database_url or build_database_url())
    factory = session_factory(engine)
    summary: dict = {
        "fetched": 0,
        "persisted": {},
        "watermark": None,
        "complete": False,
        "error": None,
    }
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            result = await backfill_awards(
                client,
                factory,
                max_pages=max_pages,
                recency_days=recency_days,
                overlap_days=overlap_days,
            )
            summary.update(result)
    except httpx.HTTPError as exc:
        logger.error("TED award backfill failed - public source unreachable: %s", exc)
        summary["error"] = f"TED unreachable: {exc}"
        watermark = await get_award_watermark(
            factory, recency_days=recency_days, overlap_days=overlap_days
        )
        summary["watermark"] = str(watermark) if watermark else None
    finally:
        await engine.dispose()
    return summary


__all__ = [
    "AWARD_REQUESTED_FIELDS",
    "BACKFILL_OVERLAP_DAYS",
    "BACKFILL_RECENCY_DAYS",
    "AwardNotice",
    "backfill_awards",
    "extract_awards_from_notices",
    "get_award_watermark",
    "parse_award",
    "persist_awards",
    "run_award_backfill",
    "run_award_ingest",
    "search_awards",
]
