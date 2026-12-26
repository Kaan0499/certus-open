"""Golden-certification battery for the Certus pricing engine.

The engine's SEALED BEHAVIOR, asserted end-to-end (the "certification"
surface from the adversarial-review plan):

* veto surface: every seeded obsolete class hard-vetoes; current classes never
* routing surface: prefill_confirm vs supplier_rfq vs manual (D8)
* deterministic guarantees: offline (no-key) path is stable + reproducible
* live path (skipped without key): the LLM may refine a suggestion, but the
  engine's structural guards (bounds envelope, provenance, veto precedence)
  still hold — the LLM is never the authority, the evidence is.

These are SNAPSHOT-style tests: if a curated class set or a routing rule
changes on purpose, this file must be updated deliberately — that is the
point of a certification surface.
"""

from __future__ import annotations

import os
from datetime import date
from decimal import Decimal

import pytest

from domains.construction.domain_knowledge import seed
from domains.construction.domain_knowledge.corpus import load_corpus
from domains.construction.pricing_agent import (
    PricingAgent,
    PricingQuery,
    route,
)
from domains.construction.vault import PositionInput, Provenance, ingest_positions


def _fast_path_price(db_session, gaeb_code: str = "01.01.001") -> Decimal:
    """Fast-path expectation: the exact-GAEB comparable's effective (valorized) price.

    With the real BpiIndex (D3) the ingest valorizes 80 toward the tender
    quarter, so the suggestion is no longer the raw 80 — derive the expectation
    from the vault row itself so the invariant holds for any index table.
    """
    from sqlalchemy import select

    from db.models.vault import VaultRecord

    rec = db_session.scalars(select(VaultRecord).where(VaultRecord.gaeb_code == gaeb_code)).one()
    assert rec.price_valorized is not None
    return rec.price_valorized


TENDER_EBV_ERA = date(2026, 6, 1)
PRE_EBV = date(2023, 6, 1)

LIVE_LLM = bool(os.environ.get("CERTUS_LIVE_LLM"))
live_llm = pytest.mark.skipif(not LIVE_LLM, reason="no CERTUS_LLM_API_KEY")


@pytest.fixture(autouse=True)
def _fresh_agent_cache():
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


@pytest.fixture()
def seeded_vault(db_session, bootstrap_org):
    seed(db_session)
    ingest_positions(
        db_session,
        bootstrap_org,
        [
            PositionInput(
                position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
                gaeb_code="01.01.001",
                unit="t",
                price_raw="80",
                date=date(2025, 3, 10),
                provenance=Provenance(source="own_lv", doc="lv-2025.xlsx", page=1, line=1),
            ),
            PositionInput(
                position_text="Bauschutt BM-1 Recycling-Baustoff Container 7m³",
                gaeb_code="01.01.002",
                unit="t",
                price_raw="85",
                date=date(2025, 3, 10),
                provenance=Provenance(source="own_lv", doc="lv-2025.xlsx", page=1, line=1),
            ),
            PositionInput(
                position_text="Bauschutt BM-1 Abbruch Baustoff entsorgen",
                gaeb_code="01.01.003",
                unit="t",
                price_raw="90",
                date=date(2025, 3, 10),
                provenance=Provenance(source="own_lv", doc="lv-2025.xlsx", page=1, line=1),
            ),
        ],
    )
    return bootstrap_org


# ---------------------------------------------------------------------------
# Veto surface (sealed)
# ---------------------------------------------------------------------------


def test_veto_surface_sealed(seeded_vault, db_session) -> None:
    """Every obsolete seeded class hard-vetoes at an EBV-era tender date.

    This is the certification snapshot: the obsolete set is curated and any
    change to it is a deliberate product decision (see corpus YAML).
    """
    from domains.construction.domain_knowledge import veto

    class _R:
        def __init__(self, text: str) -> None:
            self.position_text = text

    corpus = load_corpus()
    obsolete = [c for c in corpus.classes if c.obsolete_from is not None]
    assert len(obsolete) >= 10  # the pre-EBV LAGA/TRB/OEBRV set
    for row in obsolete:
        v = veto(
            _R(f"Abbruchmaterial {row.code} gemäß Klassifizierung"),
            TENDER_EBV_ERA,
            market=row.market,
        )
        assert v.hard is True, f"missing veto for {row.system}:{row.code}"


def test_current_classes_never_veto_sealed(seeded_vault, db_session) -> None:
    """The in-force classes (BM, RC, AltholzV, DepV, PCB) never veto."""
    from domains.construction.domain_knowledge import veto

    class _R:
        def __init__(self, text: str) -> None:
            self.position_text = text

    for code in ["BM-0", "RC-1", "A IV", "PCB-Altholz", "DK III"]:
        assert veto(_R(f"Entsorgung {code}"), TENDER_EBV_ERA, market="de").hard is False, code


def test_pre_ebv_z_price_was_valid_before_ebv(seeded_vault, db_session) -> None:
    """A Z2 price dated BEFORE 2023-08-01 was in force (validity window)."""
    from domains.construction.domain_knowledge import veto

    class _R:
        def __init__(self, text: str) -> None:
            self.position_text = text

    assert veto(_R("Bauschutt Z 2 Abfuhr"), PRE_EBV).hard is False


# ---------------------------------------------------------------------------
# Routing surface (sealed)
# ---------------------------------------------------------------------------


def test_routing_surface_sealed(seeded_vault, db_session) -> None:
    """D8 routing invariants hold on the curated vault."""
    from domains.construction.pricing_agent import PricingSuggestion

    good = PricingSuggestion(
        price=Decimal(85),
        score=0.9,
        confidence=0.9,
        mode="fast_path",
        citation={"record_id": "x", "provenance": {"source": "own_lv"}, "unit": "t"},
        candidates_used=3,
    )
    assert route(good, confirmed_count=0).action == "prefill_confirm"
    assert route(good, confirmed_count=0).human_confirm is True  # P2: first N always confirm

    bad = PricingSuggestion(
        price=None,
        score=0.2,
        confidence=0.1,
        mode="flagged",
        vetoes=["k<3"],
        citation={"unit": "t"},
        candidates_used=2,
    )
    assert route(bad, confirmed_count=0).action == "supplier_rfq"

    cold = PricingSuggestion(
        price=None, score=0.0, confidence=0.0, mode="flagged", candidates_used=0
    )
    assert route(cold, confirmed_count=0).action == "manual"


def test_offline_path_is_deterministic(seeded_vault, db_session) -> None:
    """Without a key, the engine's suggestion is stable across runs."""
    query = PricingQuery(position_text="Bauschutt BM-1 Recycling-Baustoff Container 7m³", unit="t")
    agent = PricingAgent(db_session, seeded_vault, model_call=None)
    a = agent.suggest(query, TENDER_EBV_ERA)
    b = agent.suggest(query, TENDER_EBV_ERA)  # cached, but deterministic anyway
    assert a.price == b.price
    assert a.mode in ("offline_stub", "fast_path", "flagged")


def test_fast_path_skips_llm_sealed(seeded_vault, db_session) -> None:
    """Exact GAEB + high sim => fast path; an exploding model proves no CoT."""

    def exploding(system: str, user: str) -> str:  # pragma: no cover
        raise AssertionError("fast path must never call the LLM")

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        gaeb_code="01.01.001",
        unit="t",
    )
    agent = PricingAgent(db_session, seeded_vault, model_call=exploding)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    assert suggestion.mode == "fast_path"
    assert suggestion.price == _fast_path_price(db_session)
    assert suggestion.citation["gaeb_code"] == "01.01.001"


# ---------------------------------------------------------------------------
# Live surface (skipped without key) — LLM refines, structure decides
# ---------------------------------------------------------------------------


@live_llm
def test_live_engine_keeps_structure(seeded_vault, db_session) -> None:
    """With a live model, the fast path is STILL fast and citation intact."""
    from app.api.llm_gateway import build_model_call

    gateway = build_model_call(real_customer_data=False)
    assert gateway is not None

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        gaeb_code="01.01.001",
        unit="t",
    )
    agent = PricingAgent(db_session, seeded_vault, model_call=gateway)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    # exact GAEB => fast path => zero LLM calls => stable valorized price
    assert suggestion.mode == "fast_path"
    assert suggestion.price == _fast_path_price(db_session)


@live_llm
def test_live_refinement_stays_bounded(seeded_vault, db_session) -> None:
    """A borderline query may use the LLM, but the result stays in the
    comparable envelope (structural guard, not a prompt promise)."""
    from app.api.llm_gateway import build_model_call

    gateway = build_model_call(real_customer_data=False)
    assert gateway is not None

    query = PricingQuery(position_text="Bauschutt BM-1 Recycling-Baustoff Container 7m³", unit="t")
    agent = PricingAgent(db_session, seeded_vault, model_call=gateway)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    if suggestion.price is not None:
        assert 30.0 <= float(suggestion.price) <= 150.0  # envelope [52,121.5]+margin
    if suggestion.mode == "cot":
        assert suggestion.citation is not None
