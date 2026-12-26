"""Resolver pipeline - end-to-end: raw names -> resolved entities.

Entry points:

- ``resolve_all_pending(factory)`` - resolve every unresolved EntityAlias
- ``resolve_batch(factory, names)`` - resolve a list of raw names directly
- ``get_or_create_entity(session, name, source)`` - inline resolution for
  ingestion code that needs an Entity id NOW (award_ingest)

CLI::

    python -m core.osint.resolver_pipeline --resolve-all
    python -m core.osint.resolver_pipeline --stats
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.osint.entity_resolver import (
    ResolutionDecision,
    find_mergeable_entities,
    merge_entities,
    resolve_alias,
)
from db.engine import build_database_url, create_engine, session_factory
from db.models import Entity, EntityAlias
from db.models.enums import EntityType, ResolutionMethod

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")


async def resolve_batch(
    factory: async_sessionmaker[AsyncSession],
    names: list[str],
    *,
    source: str = "manual",
    source_record_id: str | None = None,
) -> list[ResolutionDecision]:
    """Resolve a batch of raw names, creating aliases + entities as needed."""
    decisions: list[ResolutionDecision] = []
    async with factory() as session:
        candidates = await _load_candidates(session)
        for name in names:
            if not name or not name.strip():
                continue
            alias = EntityAlias(
                raw_name=name.strip(),
                source=source,
                source_record_id=source_record_id,
            )
            session.add(alias)
            await session.flush()
            decision = await resolve_alias(session, alias, candidates=candidates)
            decisions.append(decision)
            # Refresh candidate pool so later names see newly created entities.
            candidates = await _load_candidates(session)
        await session.commit()
    return decisions


async def _load_candidates(session: AsyncSession) -> list[tuple[Entity, list[str]]]:
    from core.osint.entity_resolver import _entity_candidates

    return await _entity_candidates(session)


async def get_or_create_entity(
    session: AsyncSession,
    name: str,
    *,
    source: str,
    source_record_id: str | None = None,
    entity_type: EntityType = EntityType.UNKNOWN,
) -> tuple[Entity | None, ResolutionDecision]:
    """Resolve ``name`` to an Entity NOW (creating alias + entity if needed).

    Used by ingestion (award_ingest) so award records can link to a winner
    entity immediately; the nightly resolve-all pass refines fuzzy matches
    afterwards.

    Near-miss behavior (0.5 <= conf < 0.7): the ALIAS is left unresolved for
    manual review (entity_id IS NULL) but the likely candidate entity is
    returned so the calling data record can still be attributed to a company.
    Returns ``(None, decision)`` only when there is no candidate at all.
    """
    from core.osint.entity_resolver import _entity_candidates

    raw = name.strip()
    alias = EntityAlias(
        raw_name=raw,
        source=source,
        source_record_id=source_record_id,
    )
    session.add(alias)
    await session.flush()
    decision = await resolve_alias(session, alias, candidates=await _entity_candidates(session))
    if decision.entity_id is not None:
        entity = await session.get(Entity, uuid.UUID(str(decision.entity_id)))
    elif decision.suggested_entity_id is not None:
        # Near miss: link the data record to the likely candidate, but the
        # alias itself stays unresolved (resolution_method=unresolved) so a
        # human still reviews the name.
        entity = await session.get(Entity, uuid.UUID(str(decision.suggested_entity_id)))
    else:
        entity = None
    if entity is not None and entity.entity_type == EntityType.UNKNOWN:
        entity.entity_type = entity_type
    return entity, decision


async def resolve_all_pending(
    factory: async_sessionmaker[AsyncSession],
) -> dict:
    """Resolve every EntityAlias with entity_id IS NULL. Returns stats."""
    decisions: list[dict[str, object]] = []
    total_pending = 0
    resolved = 0
    created_entities = 0
    merged_pairs = 0
    unresolved = 0
    async with factory() as session:
        result = await session.execute(select(EntityAlias).where(EntityAlias.entity_id.is_(None)))
        pending = result.scalars().all()
        total_pending = len(pending)
        candidates = await _load_candidates(session)
        for alias in pending:
            decision = await resolve_alias(session, alias, candidates=candidates)
            decisions.append(decision.as_dict())
            if decision.created:
                created_entities += 1
                # A new entity can be matched by later aliases: refresh.
                candidates = await _load_candidates(session)
            elif decision.entity_id is not None:
                resolved += 1
            else:
                unresolved += 1

        # Conservative merges: same registry_id -> one entity.
        pairs = await find_mergeable_entities(session)
        for keep, drop in pairs:
            await merge_entities(session, keep, drop)
            merged_pairs += 1

        await session.commit()

    stats = {
        "total_pending": total_pending,
        "resolved": resolved,
        "created_entities": created_entities,
        "merged_pairs": merged_pairs,
        "unresolved": unresolved,
        "decisions": decisions,
    }
    logger.info("resolution stats: %s", {k: v for k, v in stats.items() if k != "decisions"})
    return stats


async def resolution_stats(factory: async_sessionmaker[AsyncSession]) -> dict:
    """Global resolution statistics."""
    async with factory() as session:
        total_entities = (
            await session.execute(select(func.count()).select_from(Entity))
        ).scalar_one()
        total_aliases = (
            await session.execute(select(func.count()).select_from(EntityAlias))
        ).scalar_one()
        resolved_aliases = (
            await session.execute(
                select(func.count())
                .select_from(EntityAlias)
                .where(EntityAlias.entity_id.is_not(None))
            )
        ).scalar_one()
        contractors = (
            await session.execute(
                select(func.count())
                .select_from(Entity)
                .where(Entity.entity_type == EntityType.CONTRACTOR)
            )
        ).scalar_one()
    rate = (resolved_aliases / total_aliases) if total_aliases else 0.0
    return {
        "total_entities": total_entities,
        "total_aliases": total_aliases,
        "resolved_aliases": resolved_aliases,
        "unresolved_aliases": total_aliases - resolved_aliases,
        "resolution_rate": round(rate, 4),
        "contractor_entities": contractors,
        "unresolved_method": ResolutionMethod.UNRESOLVED.value,
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Certus OSINT entity resolution")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--resolve-all", action="store_true", help="resolve all pending aliases")
    group.add_argument("--stats", action="store_true", help="print resolution stats")
    parser.add_argument("--database-url", default=None, help="override DATABASE_URL")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    engine = create_engine(args.database_url or build_database_url())
    factory = session_factory(engine)

    if args.stats:
        stats = asyncio.run(resolution_stats(factory))
        print(stats)
        return 0
    if args.resolve_all:
        stats = asyncio.run(resolve_all_pending(factory))
        print(
            f"pending={stats['total_pending']} resolved={stats['resolved']} "
            f"created={stats['created_entities']} merged={stats['merged_pairs']} "
            f"unresolved={stats['unresolved']}"
        )
        return 0
    parser.error("pass --resolve-all or --stats")


if __name__ == "__main__":
    raise SystemExit(main())
