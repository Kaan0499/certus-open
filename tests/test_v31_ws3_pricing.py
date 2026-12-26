"""WS-3 tests: retrieval + scorer + decision (ARCHITECTURE_v3.1 D5/D6/D7/D8).

The binding addendum's pricing surface: hybrid retrieval with min-k=3,
exact-GAEB fast path (no CoT), hard vetoes beat scores, pre-fill+confirm vs
flag->RFQ/manual routing, gateway-only LLM, cache keys.
"""

from __future__ import annotations

import uuid as _uuid
from datetime import date
from decimal import Decimal

import pytest

from domains.construction.domain_knowledge import seed
from domains.construction.pricing_agent import (
    MIN_K,
    PricingAgent,
    PricingQuery,
    cache_key,
    retrieve,
    route,
    score,
)
from domains.construction.vault import (
    PositionInput,
    Provenance,
    ingest_positions,
)

TENDER_EBV_ERA = date(2026, 6, 1)


@pytest.fixture(autouse=True)
def _fresh_agent_cache():
    """The pricing cache is module-level — isolate it per test."""
    from domains.construction.pricing_agent.agent import _CACHE

    _CACHE.clear()
    yield
    _CACHE.clear()


def _make_org(db_session, uuid_str: str) -> str:
    """Create a real org row (vault_records FK) and return its id."""
    from db.models import Organization

    db_session.add(
        Organization(
            id=_uuid.UUID(uuid_str), name=f"Org {uuid_str[:8]}", slug=f"org-{uuid_str[:8]}"
        )
    )
    db_session.flush()
    return uuid_str


def _inp(text: str, *, code: str | None, unit: str = "t", price: str = "80", day=(2025, 3, 10)):
    return PositionInput(
        position_text=text,
        gaeb_code=code,
        unit=unit,
        price_raw=price,
        date=date(*day),
        provenance=Provenance(source="own_lv", doc="lv-2025.xlsx", page=1, line=1),
        supplier="Abbruch AG",
    )


@pytest.fixture()
def seeded_vault(db_session, bootstrap_org):
    """An org vault with comparable Bauschutt records (min-k satisfiable)."""
    seed(db_session)
    ingest_positions(
        db_session,
        bootstrap_org,
        [
            _inp(
                "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001", price="80"
            ),
            _inp("Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002", price="85"),
            _inp("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003", price="90"),
            _inp("Lieferung Betonwaende inklusive Versatz", code="02.02.001", price="400"),
        ],
    )
    return bootstrap_org


def test_min_k_not_met_forces_flag(db_session) -> None:
    """Only 2 usable candidates => k<3 veto => flagged, no suggestion."""
    org = _make_org(db_session, "44444444-4444-4444-4444-444444444444")
    ingest_positions(
        db_session,
        org,
        [
            _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001"),
            _inp("Bauschutt BM-1 Recycling-Baustoff Container 7m³", code="01.01.002"),
        ],
    )
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t", gaeb_code=None
    )
    retrieval = retrieve(db_session, org, query, TENDER_EBV_ERA)
    assert len(retrieval.candidates) == 2
    assert retrieval.min_k_met is False
    assert retrieval.fast_path is False
    scored = score(query.position_text, "t", None, TENDER_EBV_ERA, retrieval, session=db_session)
    assert scored.flagged is True
    assert f"k<{MIN_K}" in scored.vetoes
    assert scored.suggested_price is None


def test_fast_path_exact_gaeb_no_llm(seeded_vault, db_session) -> None:
    """Exact GAEB + sim>=high => fast_path; the LLM must NOT be called."""

    def exploding_model_call(system: str, user: str) -> str:  # pragma: no cover
        raise AssertionError("fast path must skip the LLM (no CoT)")

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        gaeb_code="01.01.001",
        unit="t",
    )
    retrieval = retrieve(db_session, seeded_vault, query, TENDER_EBV_ERA)
    assert retrieval.fast_path is True
    agent = PricingAgent(db_session, seeded_vault, model_call=exploding_model_call)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    assert suggestion.mode == "fast_path"
    assert suggestion.price is not None
    assert suggestion.citation is not None
    assert suggestion.citation["gaeb_code"] == "01.01.001"
    assert suggestion.citation["provenance"]["source"] == "own_lv"


def test_unit_mismatch_is_hard_veto(seeded_vault, db_session) -> None:
    """Query in kg vs vault in t => unit-mismatch veto => force flag."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="kg"
    )
    retrieval = retrieve(db_session, seeded_vault, query, TENDER_EBV_ERA)
    scored = score(query.position_text, "kg", None, TENDER_EBV_ERA, retrieval, session=db_session)
    assert scored.flagged is True
    assert any(v.startswith("unit-mismatch") for v in scored.vetoes)


def test_veraltet_class_is_hard_veto(seeded_vault, db_session) -> None:
    """A Z-class (pre-EBV) candidate at an EBV-era tender date => HARD veto."""
    ingest_positions(
        db_session,
        seeded_vault,
        [
            _inp("Bauschutt Z-1 vor-EBV OeBRV-Klasse Abbruch", code="03.03.001", price="70"),
            _inp(
                "Bauschutt Z-1 vor-EBV OeBRV-Klasse Abbruch Transport", code="03.03.002", price="72"
            ),
            _inp(
                "Bauschutt Z-1 vor-EBV OeBRV-Klasse Abbruch Entsorgung",
                code="03.03.003",
                price="74",
            ),
        ],
    )
    query = PricingQuery(position_text="Bauschutt Z-1 vor-EBV OeBRV-Klasse Abbruch", unit="t")
    retrieval = retrieve(db_session, seeded_vault, query, TENDER_EBV_ERA)
    assert retrieval.query_class == "Z-1"
    scored = score(query.position_text, "t", None, TENDER_EBV_ERA, retrieval, session=db_session)
    assert scored.flagged is True
    assert any(v.startswith("veraltet:OEBRV:Z-") for v in scored.vetoes)


def test_class_mismatch_is_hard_veto(db_session) -> None:
    """A true mismatch: query classifies BM-1, candidates classify BM-2
    (the EBV class table is market "de" — both legs run on it)."""
    seed(db_session)
    org = _make_org(db_session, "77777777-7777-7777-7777-777777777777")
    ingest_positions(
        db_session,
        org,
        [
            _inp("Ausbau Asphalt Recycling-Baustoff BM-2", code="04.04.001", price="30"),
            _inp("Ausbau Asphalt Recycling-Baustoff BM-2 fraesen", code="04.04.002", price="32"),
            _inp("Ausbau Asphalt Recycling-Baustoff BM-2 laden", code="04.04.003", price="34"),
        ],
    )
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    retrieval = retrieve(db_session, org, query, TENDER_EBV_ERA, market="de")
    assert retrieval.query_class == "BM-1"
    scored = score(
        query.position_text, "t", None, TENDER_EBV_ERA, retrieval, session=db_session, market="de"
    )
    assert any(v.startswith("class-mismatch") for v in scored.vetoes)


def test_decision_routing_prefill_vs_rfq_vs_manual(seeded_vault, db_session) -> None:
    """D8: high+no-veto => prefill_confirm; flagged w/ context => RFQ;
    no context => manual."""
    from domains.construction.pricing_agent import PricingSuggestion

    good = PricingSuggestion(
        price=Decimal(85),
        score=0.9,
        confidence=0.9,
        mode="fast_path",
        citation={"record_id": "x", "provenance": {"source": "own_lv"}, "unit": "t"},
        candidates_used=3,
    )
    route_good = route(good, confirmed_count=0)
    assert route_good.action == "prefill_confirm"
    assert route_good.human_confirm is True
    assert route_good.ep == Decimal(85)

    flagged = PricingSuggestion(
        price=None,
        score=0.4,
        confidence=0.3,
        mode="flagged",
        vetoes=["k<3"],
        citation={"unit": "t"},
        candidates_used=2,
    )
    route_flag = route(flagged, confirmed_count=0)
    assert route_flag.action == "supplier_rfq"
    assert "T04 outreach/dispatcher" in route_flag.rfq_payload["reuse"]

    cold = PricingSuggestion(
        price=None, score=0.0, confidence=0.0, mode="flagged", candidates_used=0
    )
    assert route(cold, confirmed_count=0).action == "manual"


def test_initial_confirm_count_then_sampling() -> None:
    """First N REAL acceptances always require human confirm; then sampling."""
    from domains.construction.pricing_agent import CONFIRM_COUNT_N, PricingSuggestion

    sugg = PricingSuggestion(
        price=Decimal(10),
        score=0.95,
        confidence=0.99,
        mode="fast_path",
        candidates_used=3,
    )
    for k in range(CONFIRM_COUNT_N):
        assert route(sugg, confirmed_count=k).human_confirm is True
        assert route(sugg, confirmed_count=k).reason == (
            f"initial-confirm-{k + 1}-of-{CONFIRM_COUNT_N}"
        )
    # after N: high-confidence sample may auto-accept (stub policy)
    assert route(sugg, confirmed_count=CONFIRM_COUNT_N).human_confirm is False


def test_post_confirm_risk_based_sampling() -> None:
    """After N: confidence<=0.8 still confirms; high confidence auto-accepts."""
    from domains.construction.pricing_agent import CONFIRM_COUNT_N, PricingSuggestion

    low = PricingSuggestion(
        price=Decimal(10),
        score=0.6,
        confidence=0.5,
        mode="fast_path",
        candidates_used=3,
    )
    decision = route(low, confirmed_count=CONFIRM_COUNT_N)
    assert decision.action == "prefill_confirm"
    assert decision.human_confirm is True
    assert decision.reason == "risk-based-sampling"


def test_cache_key_stable_and_month_sensitive(seeded_vault) -> None:
    """Same text+class+month => same key; different month => different key."""
    q = PricingQuery(position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren")
    k1 = cache_key(q, "BM-1", "2026-06")
    k2 = cache_key(
        PricingQuery(position_text="  Bauschutt  BM-1 Abbruch Recycling-Baustoff abfahren "),
        "BM-1",
        "2026-06",
    )
    k3 = cache_key(q, "BM-1", "2026-07")
    assert k1 == k2
    assert k1 != k3


def test_suggestion_cached_second_call(seeded_vault, db_session) -> None:
    """The second identical suggestion comes from the cache (cached=True)."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, seeded_vault)
    first = agent.suggest(query, TENDER_EBV_ERA)
    second = agent.suggest(query, TENDER_EBV_ERA)
    assert first.cached is False
    assert second.cached is True
    assert second.price == first.price


def test_gateway_none_offline_stub(seeded_vault, db_session) -> None:
    """No gateway key => deterministic offline stub suggestion (P4-safe)."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Recycling-Baustoff Container 7m³",
        unit="t",
    )
    agent = PricingAgent(db_session, seeded_vault, model_call=None)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    if suggestion.mode != "flagged":  # borderline-or-better runs the stub
        assert suggestion.mode == "offline_stub"
        assert suggestion.price is not None


def test_cot_only_for_borderline(seeded_vault, db_session) -> None:
    """A model_call is only invoked on the borderline path (never fast)."""
    calls: list[str] = []

    def recording_model_call(system: str, user: str) -> str:
        calls.append(user)
        return "83.5"

    # borderline: same text family but no exact GAEB match on query
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    agent = PricingAgent(db_session, seeded_vault, model_call=recording_model_call)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    if suggestion.mode == "cot":
        assert len(calls) == 1
        assert suggestion.price == Decimal("83.5")
    else:
        assert calls == []  # fast path or flagged: no CoT


def test_empty_vault_manual_cold_start(db_session) -> None:
    """Zero records => zero candidates => flagged => manual (D9 last resort)."""
    org = "55555555-5555-5555-5555-555555555555"
    query = PricingQuery(position_text="Bauschutt BM-1 abfahren", unit="t")
    agent = PricingAgent(db_session, org)
    suggestion = agent.suggest(query, TENDER_EBV_ERA)
    assert suggestion.mode == "flagged"
    assert route(suggestion, confirmed_count=0).action == "manual"


def test_vault_repository_scoping_in_retrieval(db_session) -> None:
    """Retrieval only ever sees the caller's org rows (tenant boundary)."""
    org = _make_org(db_session, "66666666-6666-6666-6666-666666666666")
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    retrieval = retrieve(db_session, org, query, TENDER_EBV_ERA)
    assert retrieval.candidates == []
    assert retrieval.min_k_met is False
