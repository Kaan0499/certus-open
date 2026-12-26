"""Market intelligence - aggregated Austrian construction market statistics.

Answers the "landscape" questions: how much public construction work is out
there, where, in which sectors, and how it moves over time.

- ``compute_market_snapshot`` - one (period, region, cpv-prefix) slice
- ``compute_austrian_overview`` - the headline stat (all construction, all
  Austria, last 12 months) for dashboards
- ``compute_regional_breakdown`` - one snapshot per Austrian state (9)
- ``detect_seasonality`` - monthly volume patterns (e.g. Q4 spike)
- ``trending_sectors`` - CPV sub-codes growing vs the prior period

Data sources: ``tender_notices`` (volume) and ``award_records`` (value +
winners) - both public procurement data. All math in Python for portability.

CLI::

    python -m core.osint.market_intel --compute-all
"""

from __future__ import annotations

import argparse
import asyncio
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.engine import build_database_url, create_engine, session_factory
from db.models import AwardRecord, MarketSnapshot, TenderNotice
from spec.contracts.base import utc_now

logger = logging.getLogger(__name__)

#: NUTS-2 region for each Austrian state (used by the regional breakdown).
AUSTRIAN_STATES = {
    "Burgenland": "AT11",
    "Niederösterreich": "AT12",
    "Wien": "AT13",
    "Kärnten": "AT21",
    "Steiermark": "AT22",
    "Oberösterreich": "AT31",
    "Salzburg": "AT32",
    "Tirol": "AT33",
    "Vorarlberg": "AT34",
}

#: 4-digit CPV prefixes reported by trending_sectors.
SECTOR_GROUPS = [
    ("4521", "Building construction"),
    ("4522", "Civil engineering works"),
    ("4523", "Excavation and earthmoving"),
    ("4526", "Roofing and cladding"),
    ("4531", "Electrical installation"),
    ("4533", "Plumbing and sanitary"),
    ("4540", "Finishing works"),
    ("4542", "Joinery and carpentry"),
    ("4543", "Floor and wall covering"),
    ("4544", "Painting and glazing"),
]


def _has_cpv_prefix(cpv_codes: list, prefix: str | None) -> bool:
    """True when any CPV code starts with ``prefix`` (None matches all)."""
    if prefix is None:
        return True
    return any(str(c).startswith(prefix) for c in (cpv_codes or []))


async def compute_market_snapshot(
    session: AsyncSession,
    *,
    period_start: date,
    period_end: date,
    region: str | None = None,
    cpv_prefix: str | None = None,
) -> MarketSnapshot:
    """Compute and persist one market slice; returns the stored row.

    The caller owns the session and must commit. ``compute_austrian_overview``
    and ``compute_regional_breakdown`` wrap this with their own commits.
    """
    notices = (
        (
            await session.execute(
                select(TenderNotice).where(TenderNotice.publication_date.is_not(None))
            )
        )
        .scalars()
        .all()
    )
    awards = (await session.execute(select(AwardRecord))).scalars().all()

    notices_in = [
        n
        for n in notices
        if n.publication_date is not None
        and period_start <= n.publication_date.date() <= period_end
        and _has_cpv_prefix(n.cpv_codes or [], cpv_prefix)
    ]
    awards_in = [
        a
        for a in awards
        if period_start <= a.award_date <= period_end
        and _has_cpv_prefix(a.cpv_codes or [], cpv_prefix)
    ]
    if region:
        # Notices carry authority metadata (JSON); match the NUTS code there.
        notices_in = [
            n
            for n in notices_in
            if n.contracting_authority
            and (
                region in str(n.contracting_authority.get("nuts") or "")
                or region in str(n.contracting_authority.get("region") or "")
            )
        ]
        awards_in = [a for a in awards_in if a.region == region]

    total_value = Decimal(
        sum((a.award_value or Decimal(0)) for a in awards_in if a.award_value is not None)
    )
    avg_value = (
        Decimal(total_value / len(awards_in)).quantize(Decimal("0.01")) if awards_in else None
    )

    # Only count awards with a resolved winner (None keys would inflate
    # unique_contractors - unresolved-winner awards are common).
    winner_counts = Counter(a.winner_entity_id for a in awards_in if a.winner_entity_id)
    authority_ids = {a.contracting_authority_entity_id for a in awards_in}
    authority_ids.discard(None)

    # Top contractors by value; top authorities by volume (award count).
    winner_values: defaultdict = defaultdict(Decimal)
    for a in awards_in:
        if a.winner_entity_id:
            winner_values[a.winner_entity_id] += a.award_value or Decimal(0)
    top_contractors = [
        {"entity_id": str(eid), "value": float(value)}
        for eid, value in sorted(winner_values.items(), key=lambda kv: kv[1], reverse=True)[:10]
    ]
    authority_counts = Counter(
        a.contracting_authority_entity_id for a in awards_in if a.contracting_authority_entity_id
    )
    top_authorities = [
        {"entity_id": str(aid), "awards": count} for aid, count in authority_counts.most_common(10)
    ]

    snapshot = MarketSnapshot(
        period_start=period_start,
        period_end=period_end,
        region=region,
        cpv_code_prefix=cpv_prefix,
        total_notices=len(notices_in),
        total_awards=len(awards_in),
        total_award_value=(total_value.quantize(Decimal("0.01")) if awards_in else None),
        avg_award_value=avg_value,
        unique_contractors=len(winner_counts),
        unique_authorities=len(authority_ids),
        top_contractors=top_contractors,
        top_authorities=top_authorities,
        computed_at=utc_now(),
    )
    session.add(snapshot)
    await session.flush()
    return snapshot


async def compute_austrian_overview(
    factory: async_sessionmaker[AsyncSession],
) -> MarketSnapshot:
    """Headline stat: all construction (CPV 45*), all Austria, last 12 months.

    Commits the snapshot so the row is persisted and the returned object is
    safe to read after the session closes (``expire_on_commit=False``).
    """
    end = date.today()
    start = end - timedelta(days=365)
    async with factory() as session:
        snapshot = await compute_market_snapshot(
            session,
            period_start=start,
            period_end=end,
            region=None,
            cpv_prefix="45",
        )
        await session.commit()
        return snapshot


async def compute_regional_breakdown(
    factory: async_sessionmaker[AsyncSession],
) -> list[MarketSnapshot]:
    """One snapshot per Austrian state, last 12 months each."""
    end = date.today()
    start = end - timedelta(days=365)
    async with factory() as session:
        snapshots = []
        for nuts in AUSTRIAN_STATES.values():
            snapshots.append(
                await compute_market_snapshot(
                    session,
                    period_start=start,
                    period_end=end,
                    region=nuts,
                    cpv_prefix="45",
                )
            )
        await session.commit()
        return snapshots


async def detect_seasonality(
    factory: async_sessionmaker[AsyncSession],
    *,
    cpv_prefix: str | None = None,
    years: int = 2,
) -> dict:
    """Monthly tender-volume pattern over the last ``years`` years.

    Returns ``{"monthly_averages": {MM: avg}, "peak": ..., "trough": ...}`` -
    the average tender count per calendar month across the observed period.
    """
    start = date.today().replace(day=1) - timedelta(days=years * 366)
    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(TenderNotice).where(
                        TenderNotice.publication_date.is_not(None),
                        TenderNotice.publication_date
                        >= datetime.combine(start, datetime.min.time()),
                    )
                )
            )
            .scalars()
            .all()
        )

    monthly: dict[str, int] = defaultdict(int)
    for notice in rows:
        if notice.publication_date is None:
            continue
        if not _has_cpv_prefix(notice.cpv_codes or [], cpv_prefix):
            continue
        d = notice.publication_date.date()
        monthly[f"{d.year}-{d.month:02d}"] += 1

    # Average per calendar month across the observed years.
    by_calendar_month: defaultdict = defaultdict(list)
    for key, count in monthly.items():
        by_calendar_month[int(key.split("-")[1])].append(count)
    month_avgs = {
        f"{m:02d}": round(sum(v) / len(v), 1) for m, v in sorted(by_calendar_month.items())
    }
    if not month_avgs:
        return {"monthly_averages": {}, "peak": None, "trough": None, "note": "no data"}

    peak_month = max(month_avgs, key=lambda k: month_avgs[k])
    trough_month = min(month_avgs, key=lambda k: month_avgs[k])
    return {
        "monthly_averages": month_avgs,
        "peak": f"month-{peak_month}",
        "trough": f"month-{trough_month}",
        "note": "peak/trough by average tender volume across observed years",
    }


async def trending_sectors(
    factory: async_sessionmaker[AsyncSession],
    *,
    months: int = 6,
) -> list[dict]:
    """CPV sectors growing vs the prior period.

    Compares award volume in the last ``months`` months against the same
    length immediately before; returns sectors with a positive change.
    """
    end = date.today()
    current_start = end - timedelta(days=months * 30)
    prior_start = current_start - timedelta(days=months * 30)

    async with factory() as session:
        rows = (
            (
                await session.execute(
                    select(AwardRecord).where(AwardRecord.award_date >= prior_start)
                )
            )
            .scalars()
            .all()
        )

    current: Counter = Counter()
    prior: Counter = Counter()
    for award in rows:
        sector = next(
            (
                prefix
                for prefix, _ in SECTOR_GROUPS
                if any(str(c).startswith(prefix) for c in (award.cpv_codes or []))
            ),
            None,
        )
        if sector is None:
            continue
        if award.award_date >= current_start:
            current[sector] += 1
        else:
            prior[sector] += 1

    name_of = dict(SECTOR_GROUPS)
    trends = []
    for sector in sorted(set(current) | set(prior)):
        cur = current.get(sector, 0)
        prev = prior.get(sector, 0)
        if prev == 0:
            continue
        change = (cur - prev) / prev
        trends.append(
            {
                "cpv_prefix": sector,
                "name": name_of[sector],
                "current_count": cur,
                "prior_count": prev,
                "change_pct": round(change * 100, 1),
            }
        )
    trends.sort(key=lambda t: t["change_pct"], reverse=True)
    return trends


async def compute_all(factory: async_sessionmaker[AsyncSession]) -> dict:
    """Compute overview + regional breakdown + seasonality + trends. Returns report."""
    overview = await compute_austrian_overview(factory)
    regions = await compute_regional_breakdown(factory)
    seasonality = await detect_seasonality(factory, cpv_prefix="45", years=2)
    trends = await trending_sectors(factory, months=6)
    report = {
        "overview": {
            "notices": overview.total_notices,
            "awards": overview.total_awards,
            "value": float(overview.total_award_value)
            if overview.total_award_value is not None
            else None,
            "regions": len(regions),
        },
        "seasonality": seasonality,
        "trending_sectors": trends[:3],
    }
    logger.info("market intel: %s", report)
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Certus market intelligence")
    parser.add_argument(
        "--compute-all", action="store_true", help="compute overview + regions + trends"
    )
    parser.add_argument("--database-url", default=None, help="override DATABASE_URL")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.compute_all:
        parser.error("pass --compute-all")
    engine = create_engine(args.database_url or build_database_url())
    factory = session_factory(engine)
    report = asyncio.run(compute_all(factory))
    print(report)
    return 0


__all__ = [
    "AUSTRIAN_STATES",
    "SECTOR_GROUPS",
    "compute_all",
    "compute_austrian_overview",
    "compute_market_snapshot",
    "compute_regional_breakdown",
    "detect_seasonality",
    "trending_sectors",
]


if __name__ == "__main__":
    raise SystemExit(main())
