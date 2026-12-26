"""Engine calibration tests (D11, milestone 3).

compute_stats/recommend are pure: the threshold recommendation nudges the
current default by the accept/edit outcome balance (edit-heavy orgs get a
HIGHER threshold than accept-heavy ones), confirm-count N follows the D8
trailing-window rule, and both recommendations are hard-clamped. Below 30
outcome events the report is ``insufficient_data``: stats only, no
recommendation. GET /api/v1/pricing/calibration is report-only and
org-scoped - a second org sees only its own trail.
"""

from __future__ import annotations

import uuid as _uuid
from datetime import UTC, datetime, timedelta

import pytest

from db.models import Organization
from db.models.data_strategy_events import PricingEvent

ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

_BASE = datetime(2025, 6, 1, 12, 0, 0, tzinfo=UTC)


def _ensure_org(db_session, org_id: str) -> None:
    org_uuid = _uuid.UUID(org_id)
    if db_session.get(Organization, org_uuid) is None:
        db_session.add(
            Organization(
                id=org_uuid,
                name=f"Org {org_id[:8]}",
                slug=f"org-{org_uuid.hex[:12]}",
            )
        )
        db_session.flush()


def _seed_outcome(
    db_session,
    org_id: str,
    event_type: str,
    *,
    original_confidence: float,
    created_at: datetime,
    suggestion: dict | None = None,
    original_event_id: _uuid.UUID | None = None,
) -> PricingEvent:
    event = PricingEvent(
        org_id=_uuid.UUID(org_id),
        event_type=event_type,
        original_confidence=original_confidence,
        suggestion=suggestion,
        original_event_id=original_event_id,
        created_at=created_at,
    )
    db_session.add(event)
    return event


def _seed_edit_heavy_with_accept_majority(db_session, org_id: str) -> None:
    """10 low-conf edits first, then 40 high-conf accepts (fresh trail).

    The accepts land LATER, so the D8 trailing window (last 20 outcomes) is
    pure accepts -> quality proven -> N releases to the floor.
    """
    _ensure_org(db_session, org_id)
    t = _BASE
    for i in range(9):  # + the paired edit below = 10 edits total
        _seed_outcome(
            db_session,
            org_id,
            "edit",
            original_confidence=0.55,
            created_at=t + timedelta(minutes=i),
        )
    for i in range(40):
        _seed_outcome(
            db_session,
            org_id,
            "accept",
            original_confidence=0.90,
            created_at=t + timedelta(hours=1, minutes=i),
        )
    # One PAIRED edit for the price-deviation statistic: suggested 100 -> 90.
    original = PricingEvent(
        org_id=_uuid.UUID(org_id),
        event_type="suggestion",
        confidence=0.55,
        suggestion={"price": "100"},
        created_at=t,
    )
    db_session.add(original)
    db_session.flush()
    paired = PricingEvent(
        org_id=_uuid.UUID(org_id),
        event_type="edit",
        original_event_id=original.id,
        original_confidence=0.55,
        suggestion={"corrected_price": "90"},
        created_at=t,
    )
    db_session.add(paired)
    db_session.commit()


def test_recommendation_present_clamped_and_direction(
    make_app, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """(a) 40 accepts (high conf) + 10 edits (low conf): recommendation is
    present, clamped, and the edit share pushes the threshold UP compared to
    a pure accept-heavy org.

    The threshold math assumes the documented 0.75 default, but
    ``DEFAULT_THRESHOLD`` tracks ``CERTUS_PRICING_THRESHOLD`` at scorer import
    time and the documented test-gate procedure runs the suite with 0.5 — so
    the known default is pinned for determinism.
    """
    import domains.construction.pricing_agent.calibration as calibration_module

    monkeypatch.setattr(calibration_module, "DEFAULT_THRESHOLD", 0.75)
    _seed_edit_heavy_with_accept_majority(db_session, ORG_A)
    res = make_app().get("/api/v1/pricing/calibration", headers={"X-Tenant-Id": ORG_A})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "ok"
    assert body["stats"]["accepts"] == 40
    assert body["stats"]["edits"] == 10
    rec = body["recommendation"]
    assert rec is not None
    assert 0.55 <= rec["threshold"] <= 0.90
    assert rec["confirm_count_n"] is None or 1 <= rec["confirm_count_n"] <= 20
    # Trailing window = last 20 outcomes = pure accepts -> quality proven.
    assert rec["confirm_count_n"] == 1
    # Paired edit 100 -> 90 => mean |deviation| = 0.1.
    assert body["stats"]["mean_price_deviation"] == 0.1
    # Constants in effect are echoed for the operator.
    assert body["constants_in_effect"]["threshold"] > 0
    # Direction: the SAME trail without the 10 edits (pure accept-heavy,
    # 50 accepts) must recommend a LOWER threshold.
    from domains.construction.pricing_agent.calibration import (
        EventFact,
        calibrate,
    )

    accept_heavy = [
        EventFact(
            event_type="accept",
            original_confidence=0.90,
            confidence=None,
            suggested_price=None,
            corrected_price=None,
            created_at=_BASE + timedelta(minutes=i),
        )
        for i in range(50)
    ]
    pure_accept_report = calibrate(accept_heavy)
    assert pure_accept_report.recommendation is not None
    assert rec["threshold"] > pure_accept_report.recommendation.threshold


def test_insufficient_data_below_30_events(make_app, db_session) -> None:
    """(b) 29 outcome events: stats are reported, NO recommendation."""
    _ensure_org(db_session, ORG_B)
    for i in range(29):
        _seed_outcome(
            db_session,
            ORG_B,
            "accept",
            original_confidence=0.9,
            created_at=_BASE + timedelta(minutes=i),
        )
    db_session.commit()
    res = make_app().get("/api/v1/pricing/calibration", headers={"X-Tenant-Id": ORG_B})
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["status"] == "insufficient_data"
    assert body["stats"]["accepts"] == 29
    assert body["recommendation"] is None


def test_calibration_endpoint_org_isolation(make_app, db_session) -> None:
    """(c) org B sees only its own trail - never org A's 40+10."""
    _seed_edit_heavy_with_accept_majority(db_session, ORG_A)
    _ensure_org(db_session, ORG_B)
    for i in range(3):
        _seed_outcome(
            db_session,
            ORG_B,
            "accept",
            original_confidence=0.9,
            created_at=_BASE + timedelta(minutes=i),
        )
    db_session.commit()
    client = make_app()
    res_a = client.get("/api/v1/pricing/calibration", headers={"X-Tenant-Id": ORG_A})
    res_b = client.get("/api/v1/pricing/calibration", headers={"X-Tenant-Id": ORG_B})
    assert res_a.status_code == 200, res_a.text
    assert res_b.status_code == 200, res_b.text
    body_a, body_b = res_a.json(), res_b.json()
    assert body_a["org_id"] == ORG_A
    assert body_b["org_id"] == ORG_B
    assert body_a["stats"]["accepts"] == 40
    assert body_b["stats"]["accepts"] == 3
    assert body_b["status"] == "insufficient_data"


def test_pure_threshold_clamps_at_extreme_rates(monkeypatch: pytest.MonkeyPatch) -> None:
    """(d) the hard clamps hold even for impossible outcome rates.

    Pins ``DEFAULT_THRESHOLD`` to the documented 0.75 default: the extreme
    rates must push the raw recommendation past BOTH clamps, which only holds
    when the recommendation starts from 0.75 (the suite gate runs with
    ``CERTUS_PRICING_THRESHOLD=0.5``, which would silently lower the baseline).
    """
    import domains.construction.pricing_agent.calibration as calibration_module
    from domains.construction.pricing_agent.calibration import (
        THRESHOLD_MAX,
        THRESHOLD_MIN,
        CalibrationStats,
        recommend,
    )

    monkeypatch.setattr(calibration_module, "DEFAULT_THRESHOLD", 0.75)

    def stats(edit_rate: float, accept_rate: float) -> CalibrationStats:
        return CalibrationStats(
            total_suggestions=100,
            accepts=int(accept_rate * 100),
            edits=int(edit_rate * 100),
            flags=0,
            sample_size=100,
            accept_rate=accept_rate,
            edit_rate=edit_rate,
            flag_rate=0.0,
            mean_confidence_accepted=None,
            mean_confidence_edited=None,
            p25_confidence_accepted=None,
            p75_confidence_edited=None,
            mean_price_deviation=None,
            trailing_sample_size=20,
            trailing_accept_rate=accept_rate,
        )

    clamped_low = recommend(stats(edit_rate=-1.0, accept_rate=2.0))
    clamped_high = recommend(stats(edit_rate=2.0, accept_rate=-1.0))
    assert clamped_low is not None and clamped_low.threshold == THRESHOLD_MIN
    assert clamped_high is not None and clamped_high.threshold == THRESHOLD_MAX


def test_pure_confirm_n_rules() -> None:
    """(e) D8 window: <10 trailing outcomes -> no N; proven -> 1; not -> 20."""
    from domains.construction.pricing_agent.calibration import (
        EventFact,
        calibrate,
    )

    def fact(event_type: str, minute: int) -> EventFact:
        return EventFact(
            event_type=event_type,
            original_confidence=0.8,
            confidence=None,
            suggested_price=None,
            corrected_price=None,
            created_at=_BASE + timedelta(minutes=minute),
        )

    # 5 accepts only: sample < 30 -> insufficient overall.
    small = calibrate([fact("accept", i) for i in range(5)])
    assert small.status == "insufficient_data"

    # 10 accepts + 10 edits (>= 30 events comes from flags below): trailing
    # window = 20 outcomes at accept-rate 0.5 -> NOT proven -> N tightens.
    many = [fact("accept", i) for i in range(10)]
    many += [fact("edit", 100 + i) for i in range(10)]
    many += [fact("flag", 200 + i) for i in range(15)]  # push sample over 30
    proven_not = calibrate(many)
    assert proven_not.status == "ok"
    assert proven_not.recommendation is not None
    assert proven_not.recommendation.confirm_count_n == 20

    # 20 accepts + 20 flags: trailing window = 20 accepts at rate 1.0 -> N=1.
    proven = calibrate(
        [fact("accept", i) for i in range(20)] + [fact("flag", 100 + i) for i in range(15)]
    )
    assert proven.recommendation is not None
    assert proven.recommendation.confirm_count_n == 1
