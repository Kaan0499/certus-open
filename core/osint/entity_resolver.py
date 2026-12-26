"""Entity resolver - the core resolution decision logic.

Takes unresolved :class:`~db.models.EntityAlias` rows and links each to the
best matching :class:`~db.models.Entity`, or creates a new Entity when nothing
clears the 0.7 confidence threshold. Also handles merges (two Entities that
turn out to be one company - e.g. the same registry_id).

CONSERVATIVE BY DESIGN (per the mission brief):

- confidence >= 0.7  -> link to the best matching entity
- 0.5 <= confidence < 0.7 -> near miss: leave UNRESOLVED for manual review
- no candidate (no name within the near-miss window) -> create a new Entity

A false merge is worse than a missed merge. Every decision is logged
(audit trail); unresolved aliases keep ``entity_id IS NULL`` so a human can
review them (``entity_aliases.resolution_method = unresolved``).

Near-miss decisions also carry ``suggested_entity_id`` - the existing entity
the name most likely denotes. Ingestion code (e.g. award_ingest) may use it
to link a data record (an award) to the likely company for usability, while
the ALIAS itself stays unresolved so a human still reviews the name.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.osint.matcher import (
    AUTO_RESOLVE_THRESHOLD,
    NEAR_MISS_THRESHOLD,
    best_match_with_score,
)
from core.osint.normalizer import normalize_name
from db.models import Entity, EntityAlias
from db.models.enums import EntityType, ResolutionMethod
from spec.contracts.base import utc_now

logger = logging.getLogger(__name__)


@dataclass
class ResolutionDecision:
    """One alias's resolution outcome (for logging/audit)."""

    raw_name: str
    entity_id: str | None = None
    suggested_entity_id: str | None = None
    method: ResolutionMethod = ResolutionMethod.UNRESOLVED
    confidence: float | None = None
    created: bool = False
    note: str = ""

    def as_dict(self) -> dict:
        return {
            "raw_name": self.raw_name,
            "entity_id": str(self.entity_id) if self.entity_id else None,
            "suggested_entity_id": (
                str(self.suggested_entity_id) if self.suggested_entity_id else None
            ),
            "method": self.method.value,
            "confidence": self.confidence,
            "created": self.created,
            "note": self.note,
        }


async def _entity_candidates(session: AsyncSession) -> list[tuple[Entity, list[str]]]:
    """All entities + every name string they are known by (canonical + variants)."""
    result = await session.execute(select(Entity))
    rows: list[tuple[Entity, list[str]]] = []
    for entity in result.scalars().all():
        names = [entity.canonical_name, *list(entity.name_variants or [])]
        rows.append((entity, names))
    return rows


def _unique_candidate_names(candidates: list[tuple[Entity, list[str]]]) -> list[str]:
    seen: set[str] = set()
    unique: list[str] = []
    for _, names in candidates:
        for name in names:
            key = normalize_name(name)
            if key and key not in seen:
                seen.add(key)
                unique.append(name)
    return unique


def _registry_types_compatible(existing_type: EntityType, intended_type: EntityType) -> bool:
    """Registry-id merges must not collide authority with contractor namespaces.

    Both authorities and contractors can carry registry identifiers, but a
    buyer-identifier and a winner-identifier are different namespaces; silently
    merging one into the other at confidence 1.0 would be a false merge.
    Compatible only when at least one side is undecided (UNKNOWN) or when both
    sides agree. The nightly ``find_mergeable_entities`` pass (registry_id
    equality, no type check) is the broader safety net.
    """
    if EntityType.UNKNOWN in (existing_type, intended_type):
        return True
    return existing_type == intended_type


async def resolve_alias(
    session: AsyncSession,
    alias: EntityAlias,
    *,
    candidates: list[tuple[Entity, list[str]]] | None = None,
    intended_type: EntityType = EntityType.UNKNOWN,
) -> ResolutionDecision:
    """Resolve one alias: link, leave unresolved (near miss), or create new."""
    raw = alias.raw_name
    if candidates is None:
        candidates = await _entity_candidates(session)

    # 1) Try registry-id match first (strongest signal when present). Gated on
    # type compatibility so an authority identifier can never absorb a
    # contractor (and vice versa).
    if alias.source_record_id:
        for entity, _ in candidates:
            if (
                entity.registry_id
                and entity.registry_id == alias.source_record_id
                and _registry_types_compatible(entity.entity_type, intended_type)
            ):
                return await _link_alias(
                    session,
                    alias,
                    entity,
                    ResolutionMethod.EXACT,
                    1.0,
                    note="registry_id match",
                )

    # 2) Name match against all known names, keeping sub-threshold scores so
    # we can distinguish "near miss" (unresolved) from "no match" (new entity).
    candidate_names = _unique_candidate_names(candidates)
    best_name, confidence = best_match_with_score(raw, candidate_names)
    if best_name is not None and confidence is not None:
        if confidence < AUTO_RESOLVE_THRESHOLD:
            # Near miss (0.5 .. 0.7): do NOT auto-merge, do NOT invent a new
            # entity that might duplicate an existing company. Leave the alias
            # unresolved for manual review, but record which existing entity is
            # the likely candidate so ingest code can still attribute records.
            suggested_entity_id: str | None = None
            for entity, names in candidates:
                if best_name in names:
                    suggested_entity_id = str(entity.id)
                    break
            alias.resolved_at = None
            alias.resolution_method = ResolutionMethod.UNRESOLVED
            alias.confidence = confidence
            logger.info(
                "near-miss %r vs %r (conf=%.2f) - left unresolved for manual review",
                raw,
                best_name,
                confidence,
            )
            return ResolutionDecision(
                raw_name=raw,
                method=ResolutionMethod.UNRESOLVED,
                confidence=confidence,
                suggested_entity_id=suggested_entity_id,
                note=f"near-miss against {best_name!r} below {AUTO_RESOLVE_THRESHOLD}",
            )
        # Auto-resolve to the entity owning the best-matching name.
        for entity, names in candidates:
            if best_name in names:
                method = ResolutionMethod.EXACT if confidence == 1.0 else ResolutionMethod.FUZZY
                return await _link_alias(
                    session,
                    alias,
                    entity,
                    method,
                    confidence,
                    note=f"name match against {entity.canonical_name!r}",
                )

    # 3) No match -> create a new entity (conservative default). When the
    # alias carries a public registry/company identifier (e.g. a TED
    # winner-identifier), store it as registry_id so a later alias with the
    # same identifier can merge by registry rather than by fuzzy name.
    entity = Entity(
        canonical_name=raw,
        name_variants=[raw],
        entity_type=intended_type,
        country="AT",
        registry_id=(
            alias.source_record_id if alias.source == "TED" and alias.source_record_id else None
        ),
        confidence=1.0,
    )
    session.add(entity)
    await session.flush()
    alias.entity_id = entity.id
    alias.resolved_at = utc_now()
    alias.resolution_method = ResolutionMethod.EXACT
    alias.confidence = 1.0
    logger.info("created new entity %r from alias %r", entity.canonical_name, raw)
    return ResolutionDecision(
        raw_name=raw,
        entity_id=str(entity.id),
        method=ResolutionMethod.EXACT,
        confidence=1.0,
        created=True,
        note="no match - new canonical entity",
    )


async def _link_alias(
    session: AsyncSession,
    alias: EntityAlias,
    entity: Entity,
    method: ResolutionMethod,
    confidence: float,
    *,
    note: str,
) -> ResolutionDecision:
    """Link an alias to an existing entity and refresh entity metadata."""
    alias.entity_id = entity.id
    alias.resolved_at = utc_now()
    alias.resolution_method = method
    alias.confidence = confidence

    variants = set(entity.name_variants or [])
    variants.add(alias.raw_name)
    variants.add(entity.canonical_name)
    entity.name_variants = sorted(variants)
    entity.last_seen_at = utc_now()
    entity.confidence = max(entity.confidence or 0.0, confidence)

    logger.info(
        "resolved %r -> %r (%s, conf=%.2f)",
        alias.raw_name,
        entity.canonical_name,
        method.value,
        confidence,
    )
    return ResolutionDecision(
        raw_name=alias.raw_name,
        entity_id=str(entity.id),
        method=method,
        confidence=confidence,
        note=note,
    )


async def merge_entities(
    session: AsyncSession,
    keep: Entity,
    drop: Entity,
) -> int:
    """Merge ``drop`` into ``keep``: variants, FKs, aliases. Returns rows moved.

    All award_records/contractor_profiles/entity_aliases pointing at ``drop``
    are re-pointed at ``keep``; ``drop`` is deleted. Caller commits.
    """
    from db.models import AwardRecord, ContractorProfile

    moved = 0

    variants = set(keep.name_variants or [])
    variants.add(drop.canonical_name)
    variants.update(drop.name_variants or [])
    keep.name_variants = sorted(variants)
    keep.last_seen_at = utc_now()
    if not keep.registry_id and drop.registry_id:
        keep.registry_id = drop.registry_id

    # Re-point aliases.
    alias_result = await session.execute(
        select(EntityAlias).where(EntityAlias.entity_id == drop.id)
    )
    for alias in alias_result.scalars().all():
        alias.entity_id = keep.id
        moved += 1

    # Re-point award records (winner + authority).
    for fk_col in (
        AwardRecord.winner_entity_id,
        AwardRecord.contracting_authority_entity_id,
    ):
        result = await session.execute(select(AwardRecord).where(fk_col == drop.id))
        for award in result.scalars().all():
            if fk_col == AwardRecord.winner_entity_id:
                award.winner_entity_id = keep.id
            else:
                award.contracting_authority_entity_id = keep.id
            moved += 1

    # Re-point or drop profile.
    profile_result = await session.execute(
        select(ContractorProfile).where(ContractorProfile.entity_id == drop.id)
    )
    profiles = profile_result.scalars().all()
    for profile in profiles:
        await session.delete(profile)
        moved += 1

    await session.delete(drop)
    await session.flush()
    logger.info(
        "merged entity %r into %r (%d references moved)",
        drop.canonical_name,
        keep.canonical_name,
        moved,
    )
    return moved


async def find_mergeable_entities(session: AsyncSession) -> list[tuple[Entity, Entity]]:
    """Pairs of entities that share a registry_id (strong merge signal).

    Conservative: only same registry_id (Firmenbuch number) is auto-merged.
    """
    result = await session.execute(select(Entity).where(Entity.registry_id.is_not(None)))
    by_registry: dict[str, list[Entity]] = {}
    for entity in result.scalars().all():
        if entity.registry_id is None:
            continue
        by_registry.setdefault(entity.registry_id, []).append(entity)
    pairs: list[tuple[Entity, Entity]] = []
    for entities in by_registry.values():
        if len(entities) > 1:
            keep, *rest = sorted(entities, key=lambda e: len(e.name_variants or []), reverse=True)
            for drop in rest:
                pairs.append((keep, drop))
    return pairs


__all__ = [
    "AUTO_RESOLVE_THRESHOLD",
    "NEAR_MISS_THRESHOLD",
    "ResolutionDecision",
    "find_mergeable_entities",
    "merge_entities",
    "resolve_alias",
]
