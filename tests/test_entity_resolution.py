"""Phase OSINT: entity resolution engine tests.

Covers normalizer + matcher + resolver pipeline behaviors required by the
brief: exact match, suffix normalization, umlaut handling, fuzzy typo match,
non-match, registry_id merge, and batch resolution.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

import db.models  # noqa: F401
from core.osint.matcher import match_names
from core.osint.normalizer import normalize_name, strip_legal_suffix
from core.osint.resolver_pipeline import (
    get_or_create_entity,
    resolution_stats,
    resolve_all_pending,
    resolve_batch,
)
from db.base import Base
from db.engine import create_memory_engine, session_factory
from db.models import Entity, EntityAlias
from db.models.enums import ResolutionMethod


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


class TestNormalizer:
    def test_suffix_stripping(self) -> None:
        # strip_legal_suffix returns the lowercased comparison form.
        assert strip_legal_suffix("Bau GmbH") == "bau"
        assert strip_legal_suffix("Bau Gesellschaft mbH") == "bau"
        assert strip_legal_suffix("Bau GmbH & Co KG") == "bau"
        assert normalize_name("Bau GmbH & Co KG") == "bau"

    def test_umlauts(self) -> None:
        assert normalize_name("Müller Bau") == normalize_name("Mueller Bau")

    def test_prefix_and_case(self) -> None:
        assert normalize_name("Firma Belgor Bau") == "belgor bau"
        assert normalize_name("BAU GMBH") == "bau"

    def test_abbreviations(self) -> None:
        assert normalize_name("Bau Ges. mbH") == normalize_name("Bau Gesellschaft mbH")
        assert normalize_name("Mayer u. Söhne Bau GmbH") == "mayer und soehne bau"

    def test_empty(self) -> None:
        assert normalize_name("") == ""
        assert normalize_name("GmbH") == ""  # pure suffix


class TestMatcher:
    def test_exact(self) -> None:
        assert match_names("Bau GmbH", "Bau GmbH") == 1.0

    def test_suffix_equivalence(self) -> None:
        assert match_names("Bau GmbH", "Bau Gesellschaft mbH") == 1.0

    def test_umlaut_equivalence(self) -> None:
        assert match_names("Müller Bau", "Mueller Bau") == 1.0

    def test_fuzzy_typo(self) -> None:
        # "Bauunternehmung" vs "Bauunternehmen": Levenshtein 2 -> 0.9 tier.
        assert match_names("Bauunternehmung GmbH", "Bauunternehmen GmbH") == 0.9

    def test_token_overlap_order(self) -> None:
        assert match_names("Belgor Bau GmbH", "Bau Belgor GmbH") == 0.8

    def test_non_match(self) -> None:
        assert match_names("Bau GmbH", "Elektro GmbH") is None

    def test_prefix_match(self) -> None:
        # Concatenated form: no token overlap, Levenshtein > 2, one name is a
        # prefix of the other -> 0.7 tier.
        assert match_names("Nordbag", "Nordbagbau") == 0.7

    def test_near_miss_not_auto_resolved(self) -> None:
        # Partial token overlap (Jaccard 0.5): a "near miss" worth manual
        # review, but must NEVER auto-merge (below 0.7).
        assert match_names("Alpen Bau Wien", "Alpen Bau Graz") is None


class TestResolverPipeline:
    async def test_exact_and_new_entity_creation(self, factory) -> None:
        decisions = await resolve_batch(factory, ["Bau GmbH", "Elektro GmbH"])
        assert len(decisions) == 2
        async with factory() as session:
            entities = (await session.execute(select(Entity))).scalars().all()
            assert len(entities) == 2

    async def test_50_mixed_names_resolve(self, factory) -> None:
        # Distinct base names so cross-base fuzzy merges cannot happen
        # (digit-based names would collide: "0 bau" vs "1 bau" = distance 1).
        bases = [
            "Alpen",
            "Berg",
            "Central",
            "Donau",
            "Ertl",
            "Fels",
            "Granit",
            "Hubex",
            "Inn",
            "Jura",
        ]
        names = []
        for base in bases:
            names += [
                f"{base} Bau GmbH",
                f"{base} Bau Gesellschaft mbH",
                f"{base.upper()} BAU GMBH",
                f"{base} Bau Ges.m.b.H.",
                f"Unternehmen {base} Bau GmbH",
            ]
        decisions = await resolve_batch(factory, names)
        assert len(decisions) == 50
        async with factory() as session:
            entities = (await session.execute(select(Entity))).scalars().all()
            assert len(entities) == 10  # 10 unique companies, 50 aliases
            for entity in entities:
                assert len(entity.name_variants) >= 5

    async def test_get_or_create_entity_dedupes(self, factory) -> None:
        async with factory() as session:
            e1, _ = await get_or_create_entity(session, "Metallbau Selvinor GmbH", source="TED")
            e2, _ = await get_or_create_entity(session, "Metallbau Selvinor GmbH", source="TED")
            await session.commit()
            assert e1.id == e2.id
            assert e1.canonical_name == "Metallbau Selvinor GmbH"

    async def test_near_miss_leaves_alias_unresolved_with_suggestion(self, factory) -> None:
        # "Alpen Bau Graz" vs existing "Alpen Bau Wien": Jaccard 0.5 -> near
        # miss. The alias must stay unresolved (entity_id IS NULL) but the
        # decision carries the likely candidate so ingest can still attribute.
        async with factory() as session:
            first, _ = await get_or_create_entity(session, "Alpen Bau Wien GmbH", source="TED")
            second, decision = await get_or_create_entity(
                session, "Alpen Bau Graz GmbH", source="TED"
            )
            await session.commit()
            # No new entity, candidate returned for attribution.
            assert second.id == first.id
            assert decision.entity_id is None
            assert decision.suggested_entity_id == str(first.id)
            assert decision.method == ResolutionMethod.UNRESOLVED
            assert decision.confidence is not None and decision.confidence < 0.7

            aliases = (await session.execute(select(EntityAlias))).scalars().all()
            assert len(aliases) == 2
            unresolved = [a for a in aliases if a.entity_id is None]
            assert len(unresolved) == 1
            assert unresolved[0].raw_name == "Alpen Bau Graz GmbH"
            assert unresolved[0].resolution_method == ResolutionMethod.UNRESOLVED

            entities = (await session.execute(select(Entity))).scalars().all()
            assert len(entities) == 1

    async def test_resolve_all_pending_counts_near_miss_as_unresolved(self, factory) -> None:
        # A near-miss alias (entity_id IS NULL) must be counted under
        # "unresolved" by resolve_all_pending - not as resolved or created.
        async with factory() as session:
            await get_or_create_entity(session, "Alpen Bau Wien GmbH", source="TED")
            await session.commit()
        # Insert a raw unresolved near-miss alias directly (as ingest would).
        async with factory() as session:
            alias = EntityAlias(raw_name="Alpen Bau Graz GmbH", source="TED")
            session.add(alias)
            await session.commit()

        stats = await resolve_all_pending(factory)
        assert stats["total_pending"] == 1
        assert stats["resolved"] == 0
        assert stats["created_entities"] == 0
        assert stats["unresolved"] == 1
        assert stats["decisions"][0]["suggested_entity_id"] is not None

    async def test_merge_by_registry_id(self, factory) -> None:
        async with factory() as session:
            a = Entity(
                canonical_name="Beispiel GmbH",
                name_variants=["Beispiel GmbH"],
                registry_id="FN 12345a",
            )
            b = Entity(
                canonical_name="BEISPIEL Hoch- und Tiefbau Ges.m.b.H.",
                name_variants=["BEISPIEL GmbH"],
                registry_id="FN 12345a",
            )
            session.add_all([a, b])
            await session.flush()
            # An alias pointing at b should end up pointing at a after merge.
            alias = EntityAlias(raw_name="Beispiel GesmbH", entity_id=b.id, source="TED")
            session.add(alias)
            await session.commit()

        from core.osint.entity_resolver import find_mergeable_entities, merge_entities

        async with factory() as session:
            pairs = await find_mergeable_entities(session)
            assert len(pairs) == 1
            keep, drop = pairs[0]
            moved = await merge_entities(session, keep, drop)
            await session.commit()
            assert moved >= 1
            remaining = (await session.execute(select(Entity))).scalars().all()
            assert len(remaining) == 1
            aliases = (await session.execute(select(EntityAlias))).scalars().all()
            assert all(a.entity_id == keep.id for a in aliases)
            assert "Beispiel GmbH" in keep.name_variants
            assert "BEISPIEL Hoch- und Tiefbau Ges.m.b.H." in keep.name_variants

    async def test_resolution_stats(self, factory) -> None:
        await resolve_batch(factory, ["Bau GmbH", "Bau Gesellschaft mbH", "Elektro GmbH"])
        stats = await resolution_stats(factory)
        assert stats["total_entities"] == 2
        assert stats["total_aliases"] == 3
        assert stats["resolved_aliases"] == 3
        assert stats["unresolved_aliases"] == 0
        assert stats["resolution_rate"] == 1.0

    async def test_unresolved_stays_conservative(self, factory) -> None:
        # "Elektro GmbH" vs "Bau GmbH" must NOT auto-merge below 0.7.
        await resolve_batch(factory, ["Bau GmbH", "Elektro GmbH"])
        async with factory() as session:
            entities = (await session.execute(select(Entity))).scalars().all()
            assert len(entities) == 2
            aliases = (await session.execute(select(EntityAlias))).scalars().all()
            # Both aliases got linked (to their own new entities) - no cross-merge.
            assert len(aliases) == 2
            ids = {a.entity_id for a in aliases}
            assert len(ids) == 2
