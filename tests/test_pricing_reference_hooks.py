"""Pricing-reference engine hooks (Wave 1): scorer overlay, agent references,
D9 atlas level, T07 R19/R20.

The pricing ENGINE integrates the packaged references additively: the pure
scorer gets the valorized atlas match handed in by the caller (no I/O), the
agent attaches references best-effort (never raises), the D9 cold-start
resolver slots an ATLAS level between the consented-aggregate stub and the
supplier RFQ, and the rulebook evaluates R19/R20 as WARNING/INFO only - never
KO, the export gate is unchanged. These tests pin the documented behavior
(flag names, severities, level order) exactly as implemented.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from domains.construction.coldstart import ColdStartLevel
from domains.construction.compliance import run_rulebook
from domains.construction.compliance.rulebook import R19, R20
from spec.contracts.compliance import Severity
from spec.contracts.pricing_reference import AtlasMatch

TENDER_EBV_ERA = date(2026, 6, 1)

_ATLAS_TOLERANCE = Decimal("1.15")


def _fixture_atlas_match() -> AtlasMatch:
    """The Kabelbrücke match exactly as the agent resolves it (valorized).

    Data-driven: derives from the packaged example fixture through the same
    production path as ``_atlas_lookup`` / ``_atlas_estimate`` / R19, so it
    tracks whatever prices the fixture carries without hardcoding any value.
    """
    from domains.construction.pricing_atlas import (
        default_atlas_matcher,
        region_from_market,
        valorize_match,
    )

    match = default_atlas_matcher().match(
        "Kabelbrücke auslegen", unit="m", region=region_from_market("de")
    )
    assert match is not None, "the packaged fixture must contain the Kabelbrücke entry"
    return valorize_match(match)


ATLAS_MATCH = _fixture_atlas_match()
#: +15 % tolerance boundary over the valorized atlas high (same convention as
#: the scorer soft flag and R19).
ATLAS_THRESHOLD = ATLAS_MATCH.price_range.high * _ATLAS_TOLERANCE
#: A price strictly above the tolerance boundary (for the flag/R19 "fires" cases).
ABOVE_ATLAS_THRESHOLD = (ATLAS_THRESHOLD + Decimal("0.50")).quantize(Decimal("0.01"))


@pytest.fixture(autouse=True)
def _fresh_agent_cache():
    """The pricing cache is module-level — isolate it per test."""
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


def _make_org(db_session, uuid_str: str, *, market: str = "de") -> str:
    """Create a real org row (market P1b) and return its id."""
    import uuid as _uuid

    from db.models import Organization

    db_session.add(
        Organization(
            id=_uuid.UUID(uuid_str),
            name=f"Org {uuid_str[:8]}",
            slug=f"org-{uuid_str[:8]}",
            market=market,
        )
    )
    db_session.flush()
    return uuid_str


def _inp(text: str, *, code: str | None, price: str = "80"):
    from domains.construction.vault import PositionInput, Provenance

    return PositionInput(
        position_text=text,
        gaeb_code=code,
        unit="t",
        price_raw=price,
        date=date(2025, 3, 10),
        provenance=Provenance(source="own_lv", doc="lv-2025.xlsx", page=1, line=1),
        supplier="Abbruch AG",
    )


def _scored_with_atlas(db_session, org: str, *, price: str):
    """Seed 3 comparable Bauschutt records and score with the atlas injected.

    Ingestion runs with a STATIC (factor-1.0) valorizer so the suggested price
    equals the raw record price — the scorer's +15 % boundary test must not
    depend on BPI table data: the price sits relative to the fixture-derived
    atlas tolerance (``ATLAS_THRESHOLD``).
    """
    from domains.construction.domain_knowledge import seed
    from domains.construction.pricing_agent import PricingQuery, retrieve, score
    from domains.construction.vault import Valorizer, ingest_positions
    from domains.construction.vault.ingestion import StaticIndex

    seed(db_session)
    ingest_positions(
        db_session,
        org,
        [
            _inp(
                "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
                code="01.01.001",
                price=price,
            ),
            _inp(
                "Bauschutt BM-1 Recycling-Baustoff Container 7m³",
                code="01.01.002",
                price=price,
            ),
            _inp(
                "Bauschutt BM-1 Abbruch Baustoff entsorgen",
                code="01.01.003",
                price=price,
            ),
        ],
        valorizer=Valorizer(StaticIndex()),
    )
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    retrieval = retrieve(db_session, org, query, TENDER_EBV_ERA, market="de")
    assert retrieval.min_k_met is True
    scored = score(
        query.position_text,
        "t",
        None,
        TENDER_EBV_ERA,
        retrieval,
        session=db_session,
        market="de",
        atlas_match=ATLAS_MATCH,
    )
    assert scored.suggested_price is not None
    return scored


class TestScorerAtlasOverlay:
    def test_suggested_far_above_atlas_high_sets_soft_flag(self, db_session):
        """Suggested > atlas high (+15 %) => soft flag + range on the result.

        WARNING-only: the flag never forces the flag-to-RFQ routing (the hard
        vetoes are untouched) and the valorized reference range travels as
        ``atlas_range``.
        """
        org = _make_org(db_session, "90111111-1111-4111-8111-111111111111")
        scored = _scored_with_atlas(db_session, org, price=str(ABOVE_ATLAS_THRESHOLD))
        assert scored.suggested_price > ATLAS_THRESHOLD
        assert "price-outside-atlas-range" in scored.soft_flags
        assert scored.atlas_range == ATLAS_MATCH.price_range
        assert not any(v.startswith("price-outside") for v in scored.vetoes)

    def test_suggested_within_atlas_tolerance_no_flag(self, db_session):
        """Suggested at/below atlas tolerance: range set, flag absent."""
        org = _make_org(db_session, "90222222-2222-4222-8222-222222222222")
        scored = _scored_with_atlas(db_session, org, price=str(ATLAS_MATCH.price_range.high))
        assert scored.suggested_price <= ATLAS_THRESHOLD
        assert "price-outside-atlas-range" not in scored.soft_flags
        assert scored.atlas_range == ATLAS_MATCH.price_range

    def test_no_atlas_match_keeps_defaults(self, db_session):
        """Absent match => atlas_range None, reconstructed_price None, no flags.

        The scorer stays pure: without the caller-supplied match there is no
        reference field and no soft flag; the other soft flags are unchanged.
        """
        from domains.construction.domain_knowledge import seed
        from domains.construction.pricing_agent import PricingQuery, retrieve, score
        from domains.construction.vault import Valorizer, ingest_positions
        from domains.construction.vault.ingestion import StaticIndex

        seed(db_session)
        org = _make_org(db_session, "90333333-3333-4333-8333-333333333333")
        ingest_positions(
            db_session,
            org,
            [
                _inp(
                    "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
                    code="01.01.001",
                    price=str(ATLAS_MATCH.price_range.high),
                ),
                _inp(
                    "Bauschutt BM-1 Recycling-Baustoff Container 7m³",
                    code="01.01.002",
                    price=str(ATLAS_MATCH.price_range.high),
                ),
                _inp(
                    "Bauschutt BM-1 Abbruch Baustoff entsorgen",
                    code="01.01.003",
                    price=str(ATLAS_MATCH.price_range.high),
                ),
            ],
            valorizer=Valorizer(StaticIndex()),
        )
        query = PricingQuery(
            position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
        )
        retrieval = retrieve(db_session, org, query, TENDER_EBV_ERA, market="de")
        scored = score(
            query.position_text,
            "t",
            None,
            TENDER_EBV_ERA,
            retrieval,
            session=db_session,
            market="de",
        )
        baseline = scored.soft_flags
        assert scored.atlas_range is None
        assert scored.reconstructed_price is None
        assert "price-outside-atlas-range" not in scored.soft_flags
        # injecting a BELOW-tolerance atlas match adds no flag: soft flags stay
        scored_with = score(
            query.position_text,
            "t",
            None,
            TENDER_EBV_ERA,
            retrieval,
            session=db_session,
            market="de",
            atlas_match=ATLAS_MATCH,
        )
        # the below-tolerance match adds the range but NO flag: soft flags stay
        assert scored_with.atlas_range is not None
        assert scored_with.soft_flags == baseline


class TestAgentReferences:
    def test_kabelbruecke_suggestion_carries_atlas_range(self, db_session):
        """suggest() on a DE-market org attaches the valorized atlas reference.

        The empty vault forces the flagged mode, but the reference overlay is
        additive: the valorized atlas range still travels on the suggestion
        and the warnings list stays a plain (empty) list.
        """
        from domains.construction.pricing_agent import PricingAgent, PricingQuery

        org = _make_org(db_session, "90444444-4444-4444-4444-444444444444")
        agent = PricingAgent(db_session, org)
        query = PricingQuery(position_text="Kabelbrücke auslegen", unit="m")
        suggestion = agent.suggest(query, TENDER_EBV_ERA, market="de")
        assert suggestion.mode == "flagged"  # empty vault
        assert suggestion.atlas_range is not None
        assert suggestion.atlas_range == ATLAS_MATCH.price_range
        assert isinstance(suggestion.warnings, list)
        assert suggestion.warnings == []  # REVIEW warning only with a priced EP

    def test_garbage_position_text_never_raises(self, db_session):
        """The reference lookups are best-effort: garbage in, flagged out."""
        from domains.construction.pricing_agent import PricingAgent, PricingQuery

        org = _make_org(db_session, "90555555-5555-4555-8555-555555555555")
        agent = PricingAgent(db_session, org)
        query = PricingQuery(position_text="§%& ZYXXY unparseable 42 ···", unit="STK")
        suggestion = agent.suggest(query, TENDER_EBV_ERA, market="de")
        assert suggestion.mode == "flagged"
        assert suggestion.price is None


class TestColdStartAtlasLevel:
    def test_atlas_slots_into_the_d9_order(self):
        """D9 + Wave 1: atlas AFTER consented_aggregate_benchmark, BEFORE RFQ."""
        from domains.construction.coldstart import LEVEL_ORDER

        assert ColdStartLevel.ATLAS.value == "atlas"
        assert "atlas" in LEVEL_ORDER
        assert LEVEL_ORDER.index("atlas") > LEVEL_ORDER.index("consented_aggregate_benchmark")
        assert LEVEL_ORDER.index("atlas") < LEVEL_ORDER.index("supplier_rfq")

    def test_atlas_estimate_de_is_flagged_reference(self, db_session):
        """The atlas estimate is a LOW-confidence market reference, not a quote.

        Confidence 0.3 by construction, flagged ``atlas-reference``, the
        valorized mid price travels with the note "referenzpreis <source>".
        """
        from domains.construction.coldstart.hierarchy import _atlas_estimate
        from domains.construction.pricing_agent import PricingQuery

        query = PricingQuery(position_text="Kabelbrücke auslegen", unit="m")
        suggestion = _atlas_estimate(query, "de")
        assert suggestion is not None
        assert suggestion.mode == "atlas_reference"
        assert "atlas-reference" in suggestion.flags
        assert suggestion.confidence == 0.3
        assert suggestion.price == ATLAS_MATCH.price_range.mid
        assert suggestion.citation["note"] == "referenzpreis EXAMPLE"
        assert suggestion.citation["source"] == "atlas"

    def test_atlas_estimate_at_is_none(self, db_session):
        """AT market => region AT => no atlas entries => None, never a guess."""
        from domains.construction.coldstart.hierarchy import _atlas_estimate
        from domains.construction.pricing_agent import PricingQuery

        query = PricingQuery(position_text="Kabelbrücke auslegen", unit="m")
        assert _atlas_estimate(query, "at") is None


# ---------------------------------------------------------------------------
# T07 R19/R20 helpers (mirror of tests/test_t07_compliance.py)
# ---------------------------------------------------------------------------


def _pos(
    *,
    kurztext: str,
    unit: str = "m",
    item_type="GRUNDPOSITION",
):
    from spec.contracts.tender import ItemType, Position

    return Position(
        hauptgruppe="01",
        obergruppe="01",
        leistungsgruppe="01",
        unterleistungsgruppe="01",
        ordinal="01",
        kurztext=kurztext,
        quantity=Decimal("10.000"),
        unit=unit,
        item_type=ItemType[item_type],
        is_z_position=False,
        lb_reference="LB-HB 010",
    )


def _pp(
    *,
    kurztext: str,
    unit: str = "m",
    unit_price: str,
    reviewed_by=None,
):
    from spec.contracts.base import Citation
    from spec.contracts.priced import PricedPosition, PriceOrigin
    from spec.contracts.tender import ItemType

    return PricedPosition(
        position_number="01.01.01.01.01",
        kurztext=kurztext,
        quantity=Decimal("10.000"),
        unit=unit,
        unit_price=Decimal(unit_price),
        item_type=ItemType.GRUNDPOSITION,
        origin=PriceOrigin.SUPPLIER_QUOTE,
        citation=Citation(source_document_id="src_test"),
        source_quote_id="qte_test",
        confidence=1.0,
        reviewed_by=reviewed_by,
    )


def _tender(positions):
    from spec.contracts.tender import (
        Hierarchy,
        HierarchyLevel,
        HierarchyNode,
        StructuredTender,
    )

    nodes = []
    seen_paths: set[tuple[str, ...]] = set()
    for p in positions:
        gp = p.group_path
        for i in range(4):
            path = gp[: i + 1]
            if path not in seen_paths:
                level = HierarchyLevel(i + 1)
                label = p.kurztext if i == 3 else f"Group {path[-1]}"
                nodes.append(HierarchyNode(level=level, path=path, bezeichnung=label))
                seen_paths.add(path)
    return StructuredTender(
        tender_id="tnd_test",
        title="Test Tender",
        source_document_id="src_test",
        hierarchy=Hierarchy(nodes=nodes),
        positions=positions,
    )


def _plv(positions):
    from spec.contracts.priced import PricedLV

    return PricedLV(
        tender_id="tnd_test",
        source_document_id="src_test",
        positions=positions,
    )


class TestRulebookR19R20:
    def test_r19_fires_as_warning_de(self):
        """Unit price far above the valorized atlas range: WARNING, never KO."""
        pos = _pos(kurztext="Kabelbrücke auslegen", unit="m")
        tender = _tender([pos])
        plv = _plv(
            [
                _pp(
                    kurztext="Kabelbrücke auslegen",
                    unit="m",
                    unit_price=str(ABOVE_ATLAS_THRESHOLD),
                )
            ]
        )
        report = run_rulebook(plv, tender=tender, market="de")
        r19 = [v for v in report.violations if v.code == R19]
        assert len(r19) == 1, [v.code for v in report.violations]
        assert r19[0].severity == Severity.WARNING
        assert not r19[0].is_blocking

    def test_r19_silent_without_atlas_coverage_at(self):
        """AT market => region AT => no atlas entries => R19 evaluates but is
        silent (absence of a reference is never a violation)."""
        pos = _pos(kurztext="Kabelbrücke auslegen", unit="m")
        tender = _tender([pos])
        plv = _plv(
            [
                _pp(
                    kurztext="Kabelbrücke auslegen",
                    unit="m",
                    unit_price=str(ABOVE_ATLAS_THRESHOLD),
                )
            ]
        )
        report = run_rulebook(plv, tender=tender, market="at")
        assert not any(v.code == R19 for v in report.violations)
        assert R19 in report.rules_run

    def test_r20_fires_as_info_without_human_review(self):
        """Bottom-up REVIEW + no reviewed_by: INFO - the human decides."""
        pos = _pos(kurztext="Kabelbrücke auslegen, befestigen", unit="m")
        tender = _tender([pos])
        plv = _plv(
            [
                _pp(
                    kurztext="Kabelbrücke auslegen, befestigen",
                    unit="m",
                    unit_price="19.00",
                    reviewed_by=None,
                )
            ]
        )
        report = run_rulebook(plv, tender=tender, market="de")
        r20 = [v for v in report.violations if v.code == R20]
        assert len(r20) == 1, [v.code for v in report.violations]
        assert r20[0].severity == Severity.INFO
        assert not r20[0].is_blocking
        # 19.00 stays within the atlas tolerance: R19 must NOT fire here
        assert not any(v.code == R19 for v in report.violations)
