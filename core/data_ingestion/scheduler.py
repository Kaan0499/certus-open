"""Scheduled public-tender-notice ingestion.

Run once::

    python -m core.data_ingestion.scheduler --once

Run daily (loop, 24h sleep)::

    python -m core.data_ingestion.scheduler --daily

Backfill award history (resumable, watermark-advancing)::

    python -m core.data_ingestion.scheduler --once --backfill-awards --backfill-pages 20

In production this becomes a cron job or a Supabase Edge Function trigger;
``--once`` is the local/scheduled primitive. The run:

1. pulls TED construction notices (legal source),
2. pulls the USP.gv.at listing politely (respectful scrape, see usp_ingest),
3. pulls TED contract-AWARD notices (OSINT: who won what),
4. dedups across sources,
5. persists new TenderNotice rows (idempotent by notice_id),
6. persists AwardRecords + entity aliases (idempotent),
7. reports counts. Network failure is graceful (clear error, non-zero exit).

``--backfill-awards`` swaps the fresh-edge award pass for the resumable
backfill: each run advances the watermark (oldest persisted award date) and
reports ``watermark``/``complete`` so repeated cron runs grow the award table
toward the full 2-year window.
"""

from __future__ import annotations

import argparse
import asyncio
import logging

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.data_ingestion.award_ingest import run_award_backfill, run_award_ingest
from core.data_ingestion.dedup import dedup_notices
from core.data_ingestion.models import TenderNotice as IngestionTenderNotice
from core.data_ingestion.ted_ingest import search_notices
from core.data_ingestion.usp_ingest import ingest_usp_notices
from db.engine import build_database_url, create_engine, session_factory
from db.models import TenderNotice
from spec.contracts.base import utc_now

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


async def _persist_notices(
    factory: async_sessionmaker[AsyncSession], notices: list[IngestionTenderNotice]
) -> int:
    """Insert notices that are not already present (by notice_id). Idempotent."""
    inserted = 0
    async with factory() as session:
        from sqlalchemy import select

        existing_stmt = select(TenderNotice.notice_id)
        result = await session.execute(existing_stmt)
        existing = {row[0] for row in result.all()}

        for notice in notices:
            if notice.notice_id in existing:
                continue
            row = TenderNotice(
                notice_id=notice.notice_id,
                source=notice.source,
                source_url=notice.source_url,
                title=notice.title,
                description=notice.description,
                cpv_codes=notice.cpv_codes,
                country=notice.country,
                contracting_authority=(
                    notice.contracting_authority.model_dump()
                    if notice.contracting_authority is not None
                    else None
                ),
                estimated_value=notice.estimated_value,
                currency=notice.currency,
                deadline=notice.deadline,
                publication_date=notice.publication_date,
                threshold_type=notice.threshold_type,
                procedure_type=notice.procedure_type,
                award_result=notice.award_result,
                raw_xml=notice.raw_xml,
                # ingested_at must never be None (NOT NULL); the ingest
                # models default it to None, so fall back to now() here.
                ingested_at=notice.ingested_at or utc_now(),
            )
            session.add(row)
            existing.add(notice.notice_id)
            inserted += 1
        await session.commit()
    return inserted


async def run_once(
    *,
    database_url: str | None = None,
    max_pages: int = 5,
    ingest_awards: bool = True,
    award_backfill: bool = False,
    backfill_pages: int = 20,
    usp_details: bool = False,
) -> dict:
    """One ingestion pass. Returns a counts summary dict.

    ``award_backfill`` swaps the fresh-edge award pass for the resumable
    backfill (``run_award_backfill``), which advances the watermark each run
    and reports ``watermark``/``complete``. ``usp_details`` enables the
    optional USP detail-page enrichment (CPV/region; one extra polite request
    per USP notice).
    """
    engine = create_engine(database_url or build_database_url())
    factory = session_factory(engine)
    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            ted = await search_notices(client, max_pages=max_pages)
            usp = await ingest_usp_notices(max_pages=max_pages, fetch_details=usp_details)
    except httpx.HTTPError as exc:
        logger.error("ingestion failed - public source unreachable: %s", exc)
        await engine.dispose()
        raise RuntimeError(
            f"tender-notice ingestion failed (public source unreachable): {exc}"
        ) from exc

    deduped = dedup_notices([*ted, *usp])
    inserted = await _persist_notices(factory, deduped.kept)

    award_summary: dict = {}
    if ingest_awards:
        # Award ingestion is OSINT-critical but must never take the notice
        # pass down: network errors are reported, not raised.
        try:
            if award_backfill:
                award_summary = await run_award_backfill(
                    database_url=database_url, max_pages=backfill_pages
                )
            else:
                award_summary = await run_award_ingest(
                    database_url=database_url, max_pages=max_pages
                )
        except Exception as exc:  # noqa: BLE001 - graceful failure by design
            logger.error("award ingestion failed (continuing): %s", exc)
            award_summary = {"error": str(exc)}

    await engine.dispose()

    summary = {
        "fetched_ted": len(ted),
        "fetched_usp": len(usp),
        "kept_after_dedup": len(deduped.kept),
        "duplicates_merged": deduped.duplicate_count,
        "flagged_review": deduped.review_count,
        "inserted": inserted,
        "awards": award_summary,
    }
    logger.info("ingestion summary: %s", summary)
    return summary


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Certus public tender notice ingestion")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--once", action="store_true", help="run a single ingestion pass")
    group.add_argument(
        "--daily", action="store_true", help="loop with a 24h sleep (cron replacement)"
    )
    parser.add_argument("--max-pages", type=int, default=5, help="TED pages per pass")
    parser.add_argument("--no-awards", action="store_true", help="skip award-notice ingestion")
    parser.add_argument(
        "--usp-details",
        action="store_true",
        help="enrich USP notices with detail-page data (CPV/region; one extra "
        "polite request per notice, >=5s spacing)",
    )
    parser.add_argument(
        "--backfill-awards",
        action="store_true",
        help="resumable award-history backfill instead of the fresh-edge pass "
        "(advances the watermark each run; report watermark/complete)",
    )
    parser.add_argument(
        "--backfill-pages",
        type=int,
        default=20,
        help="TED pages per backfill pass (default 20)",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="override DATABASE_URL (default: env var or local SQLite)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not (args.once or args.daily):
        parser.error("pass --once or --daily")

    async def _run() -> dict:
        return await run_once(
            database_url=args.database_url,
            max_pages=args.max_pages,
            ingest_awards=not args.no_awards,
            award_backfill=args.backfill_awards,
            backfill_pages=args.backfill_pages,
            usp_details=args.usp_details,
        )

    if args.once:
        summary = asyncio.run(_run())
        awards = summary.get("awards", {})
        persisted = awards.get("persisted", {})
        backfill_note = ""
        if args.backfill_awards:
            backfill_note = (
                f" | awards_watermark {awards.get('watermark', '-')} | "
                f"awards_backfill_complete {awards.get('complete', False)}"
            )
        print(
            f"TED {summary['fetched_ted']} | USP {summary['fetched_usp']} | "
            f"kept {summary['kept_after_dedup']} | merged {summary['duplicates_merged']} | "
            f"review {summary['flagged_review']} | inserted {summary['inserted']} | "
            f"awards_fetched {awards.get('fetched', 0)} | "
            f"awards_inserted {persisted.get('awards_inserted', 0)} | "
            f"awards_skipped {persisted.get('awards_skipped', 0)}"
            f"{backfill_note}"
        )
        return 0

    # --daily: loop until interrupted (Ctrl-C) with a 24h sleep between runs.
    import time

    while True:
        try:
            asyncio.run(_run())
        except Exception as exc:  # noqa: BLE001 - keep the loop alive
            logger.error("daily run failed: %s", exc)
        time.sleep(24 * 60 * 60)


if __name__ == "__main__":
    raise SystemExit(main())
