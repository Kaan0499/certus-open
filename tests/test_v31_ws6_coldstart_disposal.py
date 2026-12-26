"""WS-6 tests: cold-start hierarchy (D9) + disposal distance logic (D10)."""

from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest

from domains.construction.coldstart import (
    ColdStartLevel,
    consented_benchmark_available,
    resolve_cold_start,
)
from domains.construction.disposal import (
    ROAD_DETOUR_FACTOR,
    DisposalRoute,
    NullGeocoder,
    haversine_km,
    road_distance_km,
)
from domains.construction.pricing_agent import PricingQuery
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


def _inp(text: str, *, code: str | None, price: str = "80"):
    return PositionInput(
        position_text=text,
        gaeb_code=code,
        unit="t",
        price_raw=price,
        date=date(2025, 3, 10),
        provenance=Provenance(source="own_lv", doc="lv.xlsx", page=1, line=1),
    )


# ---------------------------------------------------------------------------
# D9 cold start
# ---------------------------------------------------------------------------


def test_cold_start_own_vault_first(db_session, bootstrap_org) -> None:
    """A vault hit short-circuits the hierarchy at own_vault."""
    from domains.construction.domain_knowledge import seed

    seed(db_session)
    ingest_positions(
        db_session,
        bootstrap_org,
        [
            _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001"),
            _inp("Bauschutt BM-1 Recycling-Baustoff Container", code="01.01.002"),
            _inp("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003"),
        ],
    )
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
        unit="t",
        gaeb_code="01.01.001",
    )
    decision = resolve_cold_start(db_session, bootstrap_org, query, TENDER_EBV_ERA)
    assert decision.level == ColdStartLevel.OWN_VAULT
    assert decision.next_action == "suggest"
    assert decision.suggestion is not None
    assert decision.suggestion.price is not None


def test_cold_start_aggregate_requires_consent(db_session) -> None:
    """No consent => the aggregate benchmark is NOT available (DSGVO gate)."""
    assert (
        consented_benchmark_available(db_session, "88888888-8888-8888-8888-888888888888") is False
    )


def test_cold_start_consented_aggregate_benchmark_stub(db_session, bootstrap_org) -> None:
    """Granted consent unlocks the aggregate step — a STUB (cross-tenant
    aggregate layer is a non-goal this build); nothing is priced here."""
    import uuid as _u

    from db.models.dataset_artifact import DatasetArtifact
    from db.models.enums import ArtifactType, ConsentStatus

    db_session.add(
        DatasetArtifact(
            org_id=_u.UUID(bootstrap_org),
            artifact_type=ArtifactType.ONLV,
            file_sha=_u.uuid4().hex,
            file_path="datasets/consented.onlv",
            consent_status=ConsentStatus.GRANTED,
            consent_scope="aggregate-benchmark",
        )
    )
    db_session.flush()

    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    decision = resolve_cold_start(db_session, bootstrap_org, query, TENDER_EBV_ERA)
    assert decision.level == ColdStartLevel.CONSENTED_AGGREGATE_BENCHMARK
    assert decision.next_action == "benchmark_stub"
    assert decision.suggestion is None


def test_cold_start_rfq_when_no_consent(db_session, bootstrap_org) -> None:
    """Flagged vault (low classify confidence) + no consent => RFQ."""
    ingest_positions(
        db_session,
        bootstrap_org,
        [
            _inp("Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", code="01.01.001"),
            _inp("Bauschutt BM-1 Recycling-Baustoff Container", code="01.01.002"),
            _inp("Bauschutt BM-1 Abbruch Baustoff entsorgen", code="01.01.003"),
        ],
    )
    query = PricingQuery(position_text="Kies und Schotter liefern inklusive Einbau", unit="t")
    decision = resolve_cold_start(db_session, bootstrap_org, query, TENDER_EBV_ERA)
    assert decision.level == ColdStartLevel.SUPPLIER_RFW
    assert decision.next_action == "rfq"
    assert decision.rfq_payload is not None
    assert "T05 response_ingest" in decision.rfq_payload["reuse"]


def test_cold_start_manual_when_rfq_disabled(db_session, bootstrap_org) -> None:
    """RFQ disabled => manual is the last resort (D9 order)."""
    query = PricingQuery(
        position_text="Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren", unit="t"
    )
    decision = resolve_cold_start(db_session, bootstrap_org, query, TENDER_EBV_ERA, allow_rfq=False)
    assert decision.level == ColdStartLevel.MANUAL
    assert decision.next_action == "manual"


def test_cold_start_order_documented() -> None:
    """The order is the contract: vault -> aggregate -> ATLAS -> RFQ -> manual.

    Wave 1 slots the ATLAS reference level between the consented-aggregate
    stub and the supplier RFQ (pricing references, D9 + Wave 1).
    """
    from domains.construction.coldstart import LEVEL_ORDER

    assert LEVEL_ORDER == (
        "own_vault",
        "consented_aggregate_benchmark",
        "atlas",
        "supplier_rfq",
        "manual",
    )


# ---------------------------------------------------------------------------
# D10 disposal
# ---------------------------------------------------------------------------


def test_haversine_known_pair() -> None:
    """Vienna -> Linz is ~155 km great-circle (sanity vs real geography)."""
    d = haversine_km(48.2082, 16.3738, 48.3069, 14.2858)
    assert 145.0 < d < 165.0


def test_road_distance_applies_detour_factor() -> None:
    d = road_distance_km(48.2082, 16.3738, 48.3069, 14.2858)
    assert d == pytest.approx(
        haversine_km(48.2082, 16.3738, 48.3069, 14.2858) * ROAD_DETOUR_FACTOR, rel=1e-3
    )


def _route(**overrides):
    base = {
        "project_address": "Baustelle Wien",
        "project_lat": 48.2082,
        "project_lon": 16.3738,
        "facility_name": "Recyclinghof Linz",
        "facility_type": "recycling_center",
        "facility_lat": 48.3069,
        "facility_lon": 14.2858,
        "facility_classes": ["BM-1"],
    }
    base.update(overrides)
    return DisposalRoute(**base)


def test_transport_cost_math() -> None:
    """cost = distance * rate/km/t * tons, quantized to cents."""
    route = _route()
    distance = route.distance_km()
    cost = route.transport_cost(rate_per_km_ton=0.25, tons=20)
    expected = Decimal(str(distance)) * Decimal("0.25") * Decimal(20)
    assert cost == expected.quantize(Decimal("0.01"))


def test_sonderabfall_branch_flags_and_surcharge() -> None:
    """Hazardous facility => Sonderabfall branch: flag + surcharge (x2 stub)."""
    normal = _route()
    hazard = _route(facility_type="sonderabfall", facility_classes=["Sonderabfall"])
    assert normal.is_sonderabfall is False
    assert hazard.is_sonderabfall is True
    c_normal = normal.transport_cost(rate_per_km_ton=0.25, tons=20)
    c_hazard = hazard.transport_cost(rate_per_km_ton=0.25, tons=20)
    # surcharge doubles the pre-quantized total (cents may differ by rounding
    # order — tolerance one cent)
    assert float(c_hazard) == pytest.approx(2 * float(c_normal), abs=0.02)


def test_missing_coordinates_refuse_not_guess(db_session) -> None:
    """No coords + NullGeocoder => ValueError (geocoding provider OPEN)."""
    route = _route(project_lat=None, project_lon=None)
    with pytest.raises(ValueError) as excinfo:
        route.distance_km()
    assert "OPEN" in str(excinfo.value)


def test_geocoder_hook_recovers_missing_coords() -> None:
    """A real geocoder (OPEN decision) plugs in via the protocol hook."""

    class FixedGeocoder:
        def geocode(self, address: str) -> tuple[float, float] | None:
            return (48.2082, 16.3738) if "Wien" in address else None

    route = _route(project_lat=None, project_lon=None)
    assert route.distance_km(geocoder=FixedGeocoder()) > 0
    assert NullGeocoder().geocode("whatever") is None
