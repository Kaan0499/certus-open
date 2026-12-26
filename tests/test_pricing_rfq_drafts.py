"""Pricing RFQ drafts listing tests (GET /api/v1/pricing/rfq/drafts).

Read-only listing of the drafts POST /api/v1/pricing/rfq persists on the
org's pricing-RFQ pipeline: newest first, capped at 100, org-scoped. The
row carries position_text + gaeb_code read back from the draft's rendered
texts and the "draft" status marker - dispatch stays manual.
"""

from __future__ import annotations

ORG_A = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
ORG_B = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"

RFQ_BODY = {
    "position_text": "Bauschutt BM-1 Abbruch Recycling-Baustoff abfahren",
    "unit": "t",
    "gaeb_code": "01.01.001",
    "vetoes": ["k<3"],
    "note": "Bitte Menge 120 t kalkulieren.",
}


def _rfq(client, org_id: str, **overrides) -> dict:
    res = client.post(
        "/api/v1/pricing/rfq",
        headers={"X-Tenant-Id": org_id},
        json={**RFQ_BODY, **overrides},
    )
    assert res.status_code == 200, res.text
    return res.json()


def _drafts(client, org_id: str) -> list[dict]:
    res = client.get("/api/v1/pricing/rfq/drafts", headers={"X-Tenant-Id": org_id})
    assert res.status_code == 200, res.text
    return res.json()["drafts"]


def test_rfq_drafts_list_newest_first(make_app) -> None:
    """(a) Two drafts list newest first with position/GAEB/status/created_at."""
    client = make_app()
    first = _rfq(client, ORG_A)
    second = _rfq(client, ORG_A, gaeb_code="01.01.002", note=None)

    drafts = _drafts(client, ORG_A)
    assert [d["request_id"] for d in drafts] == [second["request_id"], first["request_id"]]
    [_, first_view] = drafts
    assert first_view["position_text"] == RFQ_BODY["position_text"]
    assert first_view["gaeb_code"] == "01.01.001"
    assert first_view["status"] == "draft"
    assert first_view["created_at"]
    # A draft without a GAEB code carries null (position text stays complete).
    no_code = _rfq(client, ORG_A, gaeb_code=None, note=None)
    view = next(d for d in _drafts(client, ORG_A) if d["request_id"] == no_code["request_id"])
    assert view["gaeb_code"] is None
    assert view["position_text"] == RFQ_BODY["position_text"]
    assert view["status"] == "draft"


def test_rfq_drafts_is_org_isolated(make_app) -> None:
    """Another org's drafts list never sees ORG_A's drafts."""
    client = make_app()
    _rfq(client, ORG_A)
    assert _drafts(client, ORG_B) == []
    assert len(_drafts(client, ORG_A)) == 1


def test_rfq_drafts_caps_at_100(make_app) -> None:
    """The listing caps at 100 rows (newest kept), never errors."""
    client = make_app()
    for i in range(101):
        _rfq(client, ORG_A, gaeb_code=f"01.01.{i:03d}", note=None)
    drafts = _drafts(client, ORG_A)
    assert len(drafts) == 100
    # the OLDEST draft (first created) falls out of the capped window
    assert all(d["gaeb_code"] != "01.01.000" for d in drafts)
