"""Intelligence queries - the read side of the OSINT layer.

These answer the product questions:

- ``competitors_for_tender`` - "who else bids on this type of work in this
  region at this value?" (the key competitive-intelligence feature)
- ``contractors_in_region`` - "who is active in Steiermark?"
- ``top_contractors`` - "who are the biggest players?"
- ``market_share_estimate`` - "what share of this segment does each
  contractor hold?"

All filtering happens in Python where it must (JSON-array columns like
``cpv_codes``/``active_cpv_codes`` are not portable to query with SQL across
SQLite + Postgres); scalar columns (region, dates, values) use SQL.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from db.models import AwardRecord, ContractorProfile, Entity

#: Window (days) for the segment market-share signal. Matches the award
#: backfill window (BACKFILL_RECENCY_DAYS = 730) so the share reflects the
#: same 2-year history the layer actually has.
SHARE_WINDOW_DAYS = 730


def _cpv_overlap(profile_cpvs: list, query_cpvs: list[str]) -> int:
    """Number of query CPV codes present in the profile's sector list."""
    if not profile_cpvs or not query_cpvs:
        return 0
    return len(set(profile_cpvs) & set(query_cpvs))


def _cpv_prefix_overlap(profile_cpvs: list, query_cpvs: list[str]) -> int:
    """Count of query CPV codes matching a profile code ONLY by 4-digit prefix.

    Codes that match exactly are counted by :func:`_cpv_overlap`, never here
    (so an exact match scores 2, not 2+1).
    """
    if not profile_cpvs or not query_cpvs:
        return 0
    exact = set(profile_cpvs) & set(query_cpvs)
    matches = 0
    for qc in query_cpvs:
        if qc in exact:
            continue
        prefix = qc[:4]
        if any(str(pc).startswith(prefix) for pc in profile_cpvs):
            matches += 1
    return matches


def _value_in_band(
    avg: Decimal | None,
    value_min: Decimal | None,
    value_max: Decimal | None,
) -> bool:
    """True when ``avg`` falls inside the requested value band (bounds optional)."""
    if avg is None:
        return False
    if value_min is not None and avg < value_min:
        return False
    if value_max is not None and avg > value_max:
        return False
    return value_min is not None or value_max is not None


async def _segment_shares(
    session: AsyncSession,
    cpv_codes: list[str],
    region: str | None,
    since: date,
) -> dict:
    """Share of award volume each winner holds in the tender's segment.

    The segment = awards whose CPV code matches ANY query code by 4-digit
    prefix, in ``region`` (or all of Austria), since ``since``. Returns
    ``{winner_entity_id: share}`` (shares of the segment's total value over
    the window). Awards without a published value contribute nothing, exactly
    like :func:`market_share_estimate`. Python-side filtering keeps the query
    portable across SQLite and Postgres (JSON-array columns).
    """
    prefixes = {c[:4] for c in cpv_codes}
    rows = (
        (
            await session.execute(
                select(AwardRecord).where(
                    AwardRecord.winner_entity_id.is_not(None),
                    AwardRecord.award_value.is_not(None),
                    AwardRecord.award_date >= since,
                )
            )
        )
        .scalars()
        .all()
    )
    per_winner: dict = {}
    for award in rows:
        if region and award.region != region:
            continue
        if not any(str(c).startswith(p) for c in (award.cpv_codes or []) for p in prefixes):
            continue
        per_winner[award.winner_entity_id] = per_winner.get(award.winner_entity_id, Decimal(0)) + (
            award.award_value or Decimal(0)
        )
    total = sum(per_winner.values(), Decimal(0))
    if total == 0:
        return {}
    return {eid: float(v / total) for eid, v in per_winner.items()}


def _share_points(share: float) -> int:
    """Relevance points for a winner's share of the segment's award volume.

    A contractor who takes a large slice of the recent awards in this
    exact line of work is a strong competitor, even before CPV overlap.
    """
    if share >= 0.30:
        return 4
    if share >= 0.15:
        return 3
    if share >= 0.05:
        return 2
    if share > 0:
        return 1
    return 0


async def competitors_for_tender(
    factory: async_sessionmaker[AsyncSession],
    *,
    cpv_codes: list[str],
    region: str | None = None,
    value_min: Decimal | None = None,
    value_max: Decimal | None = None,
    limit: int = 10,
) -> list[dict]:
    """Contractors most relevant to a new tender, ranked by relevance.

    Relevance score:
      +2 per exact CPV overlap, +1 per 4-digit-prefix overlap,
      +2 when active in the tender's region,
      +1 when their average contract value falls inside the value band,
      +2 when they WON something in the last 12 months (bidding strength,
         not just sector affinity),
      +1 when they won at least twice in that window (consistent activity),
      +1..+4 by their share of the segment's award volume (CPV-prefix x
         region, last 24 months): +4 at >=30 %, +3 at >=15 %, +2 at >=5 %,
         +1 for any win in the segment.

    Only contractors with at least one CPV match are returned (pure
    region/value overlap is too weak to call someone a competitor). The
    response exposes ``awards_last_12m`` and ``segment_share`` so the UI can
    explain WHY someone ranks where they do.
    """
    since = date.today() - timedelta(days=SHARE_WINDOW_DAYS)
    async with factory() as session:
        result = await session.execute(
            select(ContractorProfile).where(ContractorProfile.total_awards > 0)
        )
        profiles = list(result.scalars().all())

        entity_ids = [p.entity_id for p in profiles]
        names: dict[uuid.UUID, str] = {}
        if entity_ids:
            name_rows = await session.execute(
                select(Entity.id, Entity.canonical_name).where(Entity.id.in_(entity_ids))
            )
            names = {row[0]: row[1] for row in name_rows.all()}

        shares = await _segment_shares(session, cpv_codes, region, since)

        scored: list[dict] = []
        for profile in profiles:
            exact = _cpv_overlap(profile.active_cpv_codes, cpv_codes)
            prefixed = _cpv_prefix_overlap(profile.active_cpv_codes, cpv_codes)
            if exact == 0 and prefixed == 0:
                continue  # not in the same line of work -> not a competitor
            score = exact * 2 + prefixed
            if region and profile.active_regions and region in profile.active_regions:
                score += 2
            if _value_in_band(profile.avg_contract_value, value_min, value_max):
                score += 1
            # Recency: recent wins are the strongest proof of bidding strength.
            if profile.is_active:
                score += 2
            if (profile.awards_last_12m or 0) >= 2:
                score += 1
            # Market share: dominance of the segment's recent award volume.
            share = shares.get(profile.entity_id, 0.0)
            score += _share_points(share)
            scored.append(
                {
                    "entity_id": str(profile.entity_id),
                    "name": names.get(profile.entity_id, "unknown"),
                    "relevance_score": score,
                    "total_awards": profile.total_awards,
                    "total_award_value": (
                        float(profile.total_award_value)
                        if profile.total_award_value is not None
                        else None
                    ),
                    "avg_contract_value": (
                        float(profile.avg_contract_value)
                        if profile.avg_contract_value is not None
                        else None
                    ),
                    "active_regions": profile.active_regions or [],
                    "active_cpv_codes": profile.active_cpv_codes or [],
                    "is_active": profile.is_active,
                    "last_award_date": (
                        profile.last_award_date.isoformat() if profile.last_award_date else None
                    ),
                    "awards_last_12m": profile.awards_last_12m,
                    "segment_share": round(share, 4),
                }
            )

        scored.sort(key=lambda d: (d["relevance_score"], d["total_award_value"] or 0), reverse=True)
        return scored[:limit]


async def contractors_in_region(
    factory: async_sessionmaker[AsyncSession],
    region: str,
    *,
    active_only: bool = True,
    limit: int = 50,
) -> list[dict]:
    """Contractor profiles active in a region (e.g. 'AT22' or 'Steiermark')."""
    async with factory() as session:
        result = await session.execute(
            select(ContractorProfile).where(ContractorProfile.total_awards > 0)
        )
        profiles = result.scalars().all()
        matched = [p for p in profiles if p.active_regions and region in p.active_regions]
        if active_only:
            matched = [p for p in matched if p.is_active]
        matched.sort(key=lambda p: p.total_award_value or Decimal(0), reverse=True)
        return [
            {
                "entity_id": str(p.entity_id),
                "total_awards": p.total_awards,
                "total_award_value": (
                    float(p.total_award_value) if p.total_award_value is not None else None
                ),
                "active_regions": p.active_regions or [],
                "active_cpv_codes": p.active_cpv_codes or [],
                "is_active": p.is_active,
                "last_award_date": (p.last_award_date.isoformat() if p.last_award_date else None),
            }
            for p in matched[:limit]
        ]


async def top_contractors(
    factory: async_sessionmaker[AsyncSession],
    *,
    cpv_code: str | None = None,
    region: str | None = None,
    limit: int = 10,
) -> list[dict]:
    """Top contractors by total award value, optionally filtered by sector/region."""
    async with factory() as session:
        result = await session.execute(
            select(ContractorProfile).where(ContractorProfile.total_awards > 0)
        )
        profiles = list(result.scalars().all())

        entity_ids = [p.entity_id for p in profiles]
        names: dict[uuid.UUID, str] = {}
        if entity_ids:
            name_rows = await session.execute(
                select(Entity.id, Entity.canonical_name).where(Entity.id.in_(entity_ids))
            )
            names = {row[0]: row[1] for row in name_rows.all()}

        if cpv_code:
            prefix = cpv_code[:4]
            profiles = [
                p
                for p in profiles
                if any(str(c).startswith(prefix) for c in (p.active_cpv_codes or []))
            ]
        if region:
            profiles = [p for p in profiles if p.active_regions and region in p.active_regions]
        profiles.sort(key=lambda p: p.total_award_value or Decimal(0), reverse=True)
        return [
            {
                "entity_id": str(p.entity_id),
                "name": names.get(p.entity_id, "unknown"),
                "total_awards": p.total_awards,
                "total_award_value": (
                    float(p.total_award_value) if p.total_award_value is not None else None
                ),
                "active_regions": p.active_regions or [],
                "active_cpv_codes": p.active_cpv_codes or [],
                "is_active": p.is_active,
            }
            for p in profiles[:limit]
        ]


async def market_share_estimate(
    factory: async_sessionmaker[AsyncSession],
    *,
    cpv_code: str | None = None,
    region: str | None = None,
    period_start: date | None = None,
    period_end: date | None = None,
    limit: int = 10,
) -> dict:
    """Each contractor's share of total award value in a segment.

    Filters award_records by CPV prefix / region / period, sums value per
    winner, and returns shares that sum to ~100%. Awards without a published
    value are excluded from the value total (they cannot contribute value).
    """
    prefix = cpv_code[:4] if cpv_code else None
    async with factory() as session:
        stmt = select(AwardRecord).where(
            AwardRecord.winner_entity_id.is_not(None),
            AwardRecord.award_value.is_not(None),
        )
        if period_start:
            stmt = stmt.where(AwardRecord.award_date >= period_start)
        if period_end:
            stmt = stmt.where(AwardRecord.award_date <= period_end)
        rows = (await session.execute(stmt)).scalars().all()

        per_winner: dict = {}
        for award in rows:
            if prefix is not None and not any(
                str(c).startswith(prefix) for c in (award.cpv_codes or [])
            ):
                continue
            if region and award.region != region:
                continue
            per_winner[award.winner_entity_id] = per_winner.get(
                award.winner_entity_id, Decimal(0)
            ) + (award.award_value or Decimal(0))

        total = sum(per_winner.values(), Decimal(0))
        if total == 0:
            return {"total_value": 0.0, "segments": 0, "contractors": []}

        entity_ids = list(per_winner.keys())
        name_rows = await session.execute(
            select(Entity.id, Entity.canonical_name).where(Entity.id.in_(entity_ids))
        )
        names = {row[0]: row[1] for row in name_rows.all()}

        contractors = [
            {
                "entity_id": str(eid),
                "name": names.get(eid, "unknown"),
                "value": float(value),
                "share": round(float(value) / float(total), 4),
            }
            for eid, value in sorted(per_winner.items(), key=lambda kv: kv[1], reverse=True)
        ]
        return {
            "total_value": float(total),
            "segments": len(contractors),
            "contractors": contractors[:limit],
        }


__all__ = [
    "competitors_for_tender",
    "contractors_in_region",
    "market_share_estimate",
    "top_contractors",
]
