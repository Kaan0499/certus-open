"""Analytics router: pricing history, supplier performance, compliance outcomes.

The product already persists everything needed for decision-making
(``supplier_quotes.items`` JSONB, ``price_requests`` response timestamps,
org-scoped ``audit_log`` events) - it just never surfaced it. This router turns
that data into three tenant-scoped reporting endpoints plus CSV export.

Every endpoint is org-scoped through the standard ``get_tenant_id`` dependency
(dev header stub / authenticated membership), so one tenant can never read
another's numbers.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from datetime import datetime

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from db.models import AuditLog, PriceRequest, Supplier, SupplierQuote

from .deps import get_session, get_tenant_id

router = APIRouter(prefix="/api/v1/analytics", tags=["analytics"])


# ---------------------------------------------------------------- helpers


def _rows(session: Session, org_id: str):
    """All quotes + their supplier + request for this org (small N: in-memory)."""
    ouid = _uuid(org_id)
    quotes = session.scalars(select(SupplierQuote).where(SupplierQuote.org_id == ouid)).all()
    supplier_ids = {q.supplier_id for q in quotes}
    request_ids = {q.price_request_id for q in quotes}
    suppliers = {}
    if supplier_ids:
        suppliers = {
            s.id: s
            for s in session.scalars(
                select(Supplier).where(Supplier.org_id == ouid, Supplier.id.in_(supplier_ids))
            ).all()
        }
    requests = {}
    if request_ids:
        requests = {
            r.id: r
            for r in session.scalars(
                select(PriceRequest).where(
                    PriceRequest.org_id == ouid, PriceRequest.id.in_(request_ids)
                )
            ).all()
        }
    return quotes, suppliers, requests


def _uuid(value: str):
    import uuid as _uuid_mod

    return _uuid_mod.UUID(str(value))


def _line_prices(quote: SupplierQuote) -> list[float]:
    prices = []
    for line in quote.items or []:
        try:
            price = line.get("unit_price")
            if price is not None:
                prices.append(float(price))
        except (TypeError, ValueError):
            continue
    return prices


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() if dt else None


# ------------------------------------------------------- pricing history


def pricing_history_payload(session: Session, org_id: str) -> list[dict]:
    quotes, suppliers, _requests = _rows(session, org_id)
    points = []
    for q in sorted(quotes, key=lambda x: x.created_at):
        sup = suppliers.get(q.supplier_id)
        prices = _line_prices(q)
        points.append(
            {
                "quote_id": str(q.id),
                "supplier_id": q.supplier_id,
                "supplier_name": sup.name if sup else None,
                "date": _iso(q.created_at),
                "status": q.status.value,
                "line_count": len(q.items or []),
                "avg_unit_price": round(sum(prices) / len(prices), 4) if prices else None,
                "min_unit_price": min(prices) if prices else None,
                "max_unit_price": max(prices) if prices else None,
            }
        )
    return points


# -------------------------------------------------- supplier performance


def supplier_performance_payload(session: Session, org_id: str) -> list[dict]:
    ouid = _uuid(org_id)
    suppliers = session.scalars(select(Supplier).where(Supplier.org_id == ouid)).all()
    requests = session.scalars(select(PriceRequest).where(PriceRequest.org_id == ouid)).all()
    quotes = session.scalars(select(SupplierQuote).where(SupplierQuote.org_id == ouid)).all()

    per_supplier_requests: dict[str, list[PriceRequest]] = defaultdict(list)
    for r in requests:
        per_supplier_requests[r.supplier_id].append(r)

    quote_count: dict[str, int] = defaultdict(int)
    price_points: dict[str, list[float]] = defaultdict(list)
    last_quote_at: dict[str, datetime] = {}
    for q in quotes:
        quote_count[q.supplier_id] += 1
        prices = _line_prices(q)
        price_points[q.supplier_id].extend(prices)
        if q.supplier_id not in last_quote_at or q.created_at > last_quote_at[q.supplier_id]:
            last_quote_at[q.supplier_id] = q.created_at

    rows = []
    for s in suppliers:
        reqs = per_supplier_requests.get(s.id, [])
        sent = [r for r in reqs if r.sent_at is not None]
        responded = [r for r in reqs if r.responded_at is not None]
        on_time = [r for r in responded if r.due_at is not None and r.responded_at <= r.due_at]
        response_rate = round(len(responded) / len(sent), 4) if sent else None
        on_time_rate = round(len(on_time) / len(responded), 4) if responded else None
        avg_prices = price_points.get(s.id, [])
        rows.append(
            {
                "supplier_id": s.id,
                "name": s.name,
                "trades": list(s.trades or []),
                "requests_sent": len(sent),
                "responses_received": len(responded),
                "response_rate": response_rate,
                "on_time_rate": on_time_rate,
                "quotes_total": quote_count.get(s.id, 0),
                "avg_unit_price": round(sum(avg_prices) / len(avg_prices), 4)
                if avg_prices
                else None,
                # reliability score: contactability-weighted blend of the two
                # observable rates (None-safe; 0..1 scale).
                "reliability_score": _reliability(response_rate, on_time_rate),
                "last_quote_at": _iso(last_quote_at.get(s.id)),
            }
        )
    rows.sort(
        key=lambda r: (
            -sum(filter(None, (r["response_rate"], r["on_time_rate"]))),
            r["name"].lower(),
        )
    )
    return rows


def _reliability(response_rate: float | None, on_time_rate: float | None) -> float | None:
    parts = [p for p in (response_rate, on_time_rate) if p is not None]
    if not parts:
        return None
    weights = [1.0 if p is response_rate else 0.5 for p in parts]
    total = sum(weights)
    return round(sum(p * w for p, w in zip(parts, weights, strict=True)) / total, 4)


# ------------------------------------------------- compliance outcomes


def compliance_outcomes_payload(session: Session, org_id: str) -> dict:
    ouid = _uuid(org_id)
    events = session.scalars(select(AuditLog).where(AuditLog.org_id == ouid)).all()
    by_event: dict[str, int] = defaultdict(int)
    by_day: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ko_summaries = []
    for e in events:
        by_event[e.event.value] += 1
        day = e.created_at.date().isoformat()
        by_day[day][e.event.value] += 1
        if e.event.value in ("review_failed", "blocked") and len(ko_summaries) < 20:
            ko_summaries.append({"date": day, "summary": e.summary})

    reviews = by_event.get("review_passed", 0) + by_event.get("review_failed", 0)
    return {
        "totals": dict(sorted(by_event.items())),
        "review_pass_rate": round(by_event["review_passed"] / reviews, 4) if reviews else None,
        "blocked_events": by_event.get("blocked", 0) + by_event.get("review_failed", 0),
        "by_day": {d: dict(v) for d, v in sorted(by_day.items())},
        "recent_failures": ko_summaries,
    }


# ------------------------------------------------------------- endpoints

_CSV_FLAVORS = {
    "pricing-history": lambda s, o: pricing_history_payload(s, o),
    "supplier-performance": lambda s, o: supplier_performance_payload(s, o),
}


@router.get("/pricing-history")
def pricing_history(
    format: str | None = Query(None, pattern="^(csv|json)$"),
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
):
    """Per-quote pricing points over time for this org (JSON or CSV)."""
    payload = pricing_history_payload(session, org_id)
    if format == "csv":
        return _as_csv(payload, ["date", "supplier_name", "status", "line_count", "avg_unit_price"])
    return {"points": payload}


@router.get("/supplier-performance")
def supplier_performance(
    format: str | None = Query(None, pattern="^(csv|json)$"),
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
):
    """Response rate, on-time rate, price level and reliability per supplier."""
    payload = supplier_performance_payload(session, org_id)
    if format == "csv":
        return _as_csv(
            payload,
            [
                "name",
                "requests_sent",
                "responses_received",
                "response_rate",
                "on_time_rate",
                "quotes_total",
                "avg_unit_price",
                "reliability_score",
            ],
        )
    return {"suppliers": payload}


@router.get("/compliance-outcomes")
def compliance_outcomes(
    format: str | None = Query(None, pattern="^(csv|json)$"),
    session: Session = Depends(get_session),
    org_id: str = Depends(get_tenant_id),
):
    """KO/WARNING/blocked event totals, pass rate and daily trend."""
    payload = compliance_outcomes_payload(session, org_id)
    if format == "csv":
        rows = [{"date": day, **counts} for day, counts in payload["by_day"].items()]
        return _as_csv(rows, ["date", "review_passed", "review_failed"])
    return payload


def _as_csv(payload: list[dict], columns: list[str]) -> PlainTextResponse:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=columns, extrasaction="ignore")
    writer.writeheader()
    for row in payload:
        writer.writerow(row)
    return PlainTextResponse(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=analytics.csv"},
    )


__all__ = ["router"]
