"""Contractor intelligence profiles - computed per-contractor statistics.

Turns raw :class:`~db.models.AwardRecord` history into a denormalized
:class:`~db.models.ContractorProfile` answering: how many awards, how much
value, where, in which sectors, is the contractor active right now, and how
is their business trending (quarterly counts/values, top authorities,
average-value trend).

Computation is done in Python (not SQL) so it behaves identically on SQLite
(dev/tests) and Postgres (Supabase) - no dialect-specific date math.

CLI::

    python -m core.osint.profile_builder --rebuild-all
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.engine import build_database_url, create_engine, session_factory
from db.models import AwardRecord, ContractorProfile, Entity
from db.models.enums import EntityType
from spec.contracts.base import utc_now

logger = logging.getLogger(__name__)

#: How far back "active" looks (award in the last 12 months).
ACTIVITY_WINDOW_DAYS = 365
#: Quarters of history kept in ``profile_data``.
QUARTERS = 8
#: Number of CPV sectors retained in ``active_cpv_codes``.
TOP_CPV_COUNT = 5
#: Relative value change that counts as "rising"/"falling" (vs stable).
TREND_THRESHOLD = 0.10


def _quarter_key(d: date) -> tuple[int, int]:
    """(year, quarter) for a date."""
    return (d.year, (d.month - 1) // 3 + 1)


def _last_8_quarters(today: date | None = None) -> list[tuple[int, int]]:
    """The last QUARTERS quarters ending with the current one (oldest first)."""
    today = today or date.today()
    year, quarter = _quarter_key(today)
    keys: list[tuple[int, int]] = []
    for _ in range(QUARTERS):
        keys.append((year, quarter))
        quarter -= 1
        if quarter == 0:
            quarter = 4
            year -= 1
    return list(reversed(keys))


def _window_average(
    labels: list[str],
    quarter_values: dict[str, Decimal],
) -> Decimal | None:
    """Average quarterly value over a window of quarter labels (None if empty).

    Zero-value quarters are skipped (the average covers quarters with
    activity, which is the meaningful "typical quarterly value").
    """
    vals = [quarter_values[label] for label in labels if quarter_values[label]]
    if not vals:
        return None
    return Decimal(sum(vals) / len(vals))


def _trend_label(current_avg: Decimal | None, prior_avg: Decimal | None) -> str:
    """Classify the average-award-value trend as rising/falling/stable."""
    if current_avg is None or prior_avg is None or prior_avg == 0:
        return "insufficient_data"
    change = (current_avg - prior_avg) / prior_avg
    if change > TREND_THRESHOLD:
        return "rising"
    if change < -TREND_THRESHOLD:
        return "falling"
    return "stable"


async def _authority_names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    """Map entity UUIDs -> canonical names for the top-authorities rollup."""
    if not ids:
        return {}
    result = await session.execute(select(Entity).where(Entity.id.in_(ids)))
    return {e.id: e.canonical_name for e in result.scalars().all()}


async def build_contractor_profile(
    session: AsyncSession,
    entity_id: uuid.UUID,
) -> ContractorProfile | None:
    """Compute and upsert one contractor's profile from their award records.

    ``entity_id`` is the winner entity. Returns the (new or updated) profile
    row; ``None`` when the entity does not exist. Caller commits.
    """
    entity = await session.get(Entity, entity_id)
    if entity is None:
        return None

    result = await session.execute(
        select(AwardRecord).where(AwardRecord.winner_entity_id == entity_id)
    )
    awards = result.scalars().all()

    today = date.today()
    window_start = today - timedelta(days=ACTIVITY_WINDOW_DAYS)

    total_value = Decimal(
        sum((a.award_value or Decimal(0)) for a in awards if a.award_value is not None)
    )
    values = sorted(a.award_value for a in awards if a.award_value is not None)

    cpv_counter: Counter = Counter()
    for award in awards:
        for code in award.cpv_codes or []:
            cpv_counter[code] += 1
    top_cpvs = [code for code, _ in cpv_counter.most_common(TOP_CPV_COUNT)]

    regions = sorted({a.region for a in awards if a.region})

    first_date = min((a.award_date for a in awards), default=None)
    last_date = max((a.award_date for a in awards), default=None)

    awards_12m = [a for a in awards if a.award_date >= window_start]
    value_12m = Decimal(
        sum((a.award_value or Decimal(0)) for a in awards_12m if a.award_value is not None)
    )
    is_active = last_date is not None and last_date >= window_start

    # Quarterly rollups (last QUARTERS quarters).
    quarter_keys = _last_8_quarters(today)
    labels = [f"{k[0]}-Q{k[1]}" for k in quarter_keys]
    quarter_counts: dict[str, int] = {}
    quarter_values: dict[str, Decimal] = {}
    for label in labels:
        quarter_counts[label] = 0
        quarter_values[label] = Decimal(0)
    for award in awards:
        key = _quarter_key(award.award_date)
        label = f"{key[0]}-Q{key[1]}"
        if label in quarter_counts:
            quarter_counts[label] += 1
            if award.award_value is not None:
                quarter_values[label] += award.award_value

    # Average-value trend: the most recent 4 quarters vs the 4 before them.
    mid = len(labels) // 2
    current_avg = _window_average(labels[mid:], quarter_values)
    prior_avg = _window_average(labels[:mid], quarter_values)
    trend = _trend_label(current_avg, prior_avg)

    # Top authorities: who gives them the most work (by award count).
    authority_counter: Counter = Counter()
    for award in awards:
        if award.contracting_authority_entity_id:
            authority_counter[award.contracting_authority_entity_id] += 1
    authority_ids = set(authority_counter)
    names = await _authority_names(session, authority_ids)
    top_authorities = [
        {
            "entity_id": str(aid),
            "name": names.get(aid, "unknown"),
            "awards": count,
        }
        for aid, count in authority_counter.most_common(5)
    ]

    profile_data = {
        "quarterly_award_counts": quarter_counts,
        "quarterly_award_values": {k: str(v) for k, v in quarter_values.items()},
        "top_authorities": top_authorities,
        "average_award_value_trend": trend,
    }

    # Guard on the value LIST (not Decimal truthiness): a contractor whose
    # awards sum to zero must store 0.00, not NULL.
    avg_value = Decimal(total_value / len(values)).quantize(Decimal("0.01")) if values else None
    med_value = Decimal(str(median(values))).quantize(Decimal("0.01")) if values else None
    total_award_value = total_value.quantize(Decimal("0.01")) if values else None
    value_12m_q = value_12m.quantize(Decimal("0.01")) if awards_12m else None

    profile = await session.scalar(
        select(ContractorProfile).where(ContractorProfile.entity_id == entity_id)
    )
    if profile is None:
        profile = ContractorProfile(
            entity_id=entity_id,
            total_awards=len(awards),
            total_award_value=total_award_value,
            active_regions=regions,
            active_cpv_codes=top_cpvs,
            avg_contract_value=avg_value,
            median_contract_value=med_value,
            first_award_date=first_date,
            last_award_date=last_date,
            awards_last_12m=len(awards_12m),
            value_last_12m=value_12m_q,
            is_active=is_active,
            profile_data=profile_data,
            computed_at=utc_now(),
        )
        session.add(profile)
    else:
        profile.total_awards = len(awards)
        profile.total_award_value = total_award_value
        profile.active_regions = regions
        profile.active_cpv_codes = top_cpvs
        profile.avg_contract_value = avg_value
        profile.median_contract_value = med_value
        profile.first_award_date = first_date
        profile.last_award_date = last_date
        profile.awards_last_12m = len(awards_12m)
        profile.value_last_12m = value_12m_q
        profile.is_active = is_active
        profile.profile_data = profile_data
        profile.computed_at = utc_now()
    await session.flush()
    return profile


async def rebuild_all_profiles(
    factory: async_sessionmaker[AsyncSession],
) -> dict:
    """Rebuild profiles for every contractor entity. Returns report."""
    report = {"total_profiles": 0, "active": 0, "inactive": 0, "entities_skipped": 0}
    async with factory() as session:
        result = await session.execute(
            select(Entity).where(Entity.entity_type == EntityType.CONTRACTOR)
        )
        entities = result.scalars().all()
        for entity in entities:
            profile = await build_contractor_profile(session, entity.id)
            if profile is None:
                report["entities_skipped"] += 1
                continue
            report["total_profiles"] += 1
            if profile.is_active:
                report["active"] += 1
            else:
                report["inactive"] += 1
        await session.commit()
    logger.info("profile rebuild: %s", report)
    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Certus contractor profiles")
    parser.add_argument(
        "--rebuild-all", action="store_true", help="rebuild all contractor profiles"
    )
    parser.add_argument("--database-url", default=None, help="override DATABASE_URL")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not args.rebuild_all:
        parser.error("pass --rebuild-all")
    engine = create_engine(args.database_url or build_database_url())
    factory = session_factory(engine)
    report = asyncio.run(rebuild_all_profiles(factory))
    print(report)
    return 0


__all__ = [
    "ACTIVITY_WINDOW_DAYS",
    "QUARTERS",
    "TOP_CPV_COUNT",
    "TREND_THRESHOLD",
    "build_contractor_profile",
    "rebuild_all_profiles",
]


if __name__ == "__main__":
    raise SystemExit(main())
