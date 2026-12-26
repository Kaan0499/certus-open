"""Server-side demo bootstrap helpers (pure, deterministic).

The demo world is seeded into a freshly registered tenant so a customer who
signs up in demo mode lands in a fully-priced, realistic construction tender
(``CERTUS-DEMO-LV.onlv``) — suppliers in the directory, dispatched price
requests, and deterministic supplier replies that drive the whole pipeline to
the Preisspiegel and the compliance gate.

Everything here is PURE (stdlib-only) and deterministic, so the API layer can
drive the exact same in-process pipeline as a real upload/run while the reply
documents match the OFFLINE ``model_call`` in ``app/api/offline_model.py``.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

__all__ = [
    "DEMO_LV_PATH",
    "PRICE_LEVEL",
    "SUPPLIER_TEMPLATES",
    "base_price",
    "build_reply_text",
    "format_ep",
    "format_qty",
    "make_suppliers",
    "replay_tender",
]

ROOT = Path(__file__).resolve().parent.parent.parent

#: The committed, parseable demo tender (never a git-ignored client file).
DEMO_LV_PATH = ROOT / "datasets" / "onlv_samples" / "demo" / "CERTUS-DEMO-LV.onlv"

#: Realistic Austrian SME supplier roster. ``supplier_id`` values are stable so
#: re-seeding is idempotent; ``trades`` are filled dynamically per package.
SUPPLIER_TEMPLATES = [
    {
        "supplier_id": "sup-bodvar",
        "name": "Bodvar Bau GmbH",
        "email": "angebote@bodvar-bau.example.com",
        "city": "Lustenau",
        "postal_code": "6890",
    },
    {
        "supplier_id": "sup-kronix",
        "name": "Krone & Partner Bau KG",
        "email": "office@kronix-partner.example.com",
        "city": "Dornbirn",
        "postal_code": "6850",
    },
    {
        "supplier_id": "sup-flintstadt",
        "name": "Flintstadt Baugesellschaft m.b.H.",
        "email": "preise@flintstadt-bau.example.com",
        "city": "Feldkirch",
        "postal_code": "6800",
    },
    {
        "supplier_id": "sup-jextor",
        "name": "Jextor Bauunternehmung",
        "email": "info@jextor-bau.example.com",
        "city": "Bludenz",
        "postal_code": "6700",
    },
    {
        "supplier_id": "sup-grubon",
        "name": "Grubon Hochbau GmbH",
        "email": "angebote@grubon-hochbau.example.com",
        "city": "Bregenz",
        "postal_code": "6900",
    },
    {
        "supplier_id": "sup-hofmostern",
        "name": "Hofmostern Gewerke GmbH",
        "email": "office@hofmostern-gewerke.example.com",
        "city": "Hohenems",
        "postal_code": "6845",
    },
    {
        "supplier_id": "sup-schmid",
        "name": "Schmid Bau & Sanierung",
        "email": "info@schmid-bau.example.com",
        "city": "Hard",
        "postal_code": "6971",
    },
    {
        "supplier_id": "sup-wallyro",
        "name": "Wallyro Spezialbau KG",
        "email": "angebote@wallyro-spezial.example.com",
        "city": "Lauterach",
        "postal_code": "6923",
    },
]

#: Per-supplier price level relative to the position base price (deterministic).
PRICE_LEVEL = {
    "sup-bodvar": 1.00,
    "sup-kronix": 0.94,
    "sup-flintstadt": 1.06,
    "sup-jextor": 0.97,
    "sup-grubon": 1.03,
    "sup-hofmostern": 1.09,
    "sup-schmid": 0.91,
    "sup-wallyro": 1.12,
}

_DECIMAL = re.compile(r"^\d+(?:[.,]\d+)?$")


def base_price(position_number: str, unit: str) -> float:
    """A stable, plausible base price per position (hash-derived, unit-shaped)."""
    digest = hashlib.sha256(position_number.encode("utf-8")).hexdigest()
    seed = int(digest[:8], 16)
    unit = (unit or "").lower()
    if unit in {"m3", "to", "t"}:
        lo, hi = 20.0, 180.0
    elif unit in {"m2", "m²"}:
        lo, hi = 4.0, 95.0
    elif unit in {"stk", "pa", "st"}:
        lo, hi = 8.0, 480.0
    elif unit in {"lfm", "m"}:
        lo, hi = 6.0, 140.0
    else:
        lo, hi = 5.0, 220.0
    value = lo + (seed % 10000) / 10000.0 * (hi - lo)
    return round(value, 2)


def format_ep(value: float) -> str:
    """Austrian comma money: 1234,56."""
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_qty(value: float) -> str:
    """Quantity as written in a supplier quote: Austrian, 3 decimals."""
    return f"{value:,.3f}".replace(",", "X").replace(".", ",").replace("X", ".")


def make_suppliers(requests_info: list[dict], *, per_trade: int = 3) -> list[dict]:
    """Two+ suppliers per package trade — realistic and competitive.

    ``per_trade`` suppliers are assigned to each distinct trade in the replay
    (the API run uses the same list, so dispatch order matches the replay).
    """
    trades: list[str] = []
    for req in requests_info:
        if req["trade"] not in trades:
            trades.append(req["trade"])
    suppliers: list[dict] = []
    used: set[str] = set()
    for i, trade in enumerate(trades):
        for k in range(per_trade):
            t = SUPPLIER_TEMPLATES[(i * per_trade + k) % len(SUPPLIER_TEMPLATES)]
            base_id = t["supplier_id"]
            sid = base_id
            if sid in used:
                sid = f"{base_id}-{trade.lower()[:3]}"
                t = {**t, "supplier_id": sid}
            used.add(sid)
            suppliers.append({**t, "trades": [trade], "price_level": PRICE_LEVEL[base_id]})
    return suppliers


def replay_tender(path: Path, suppliers: list[dict]) -> tuple[object, list[dict]]:
    """Parse/package/match/dispatch in-process with the SAME supplier list the
    API run will use. Returns (tender, per-request info in dispatch order):
    [{request_index, supplier_id, trade, disclosed: [(position_number, qty, unit, kurztext)]}].
    """
    from domains.construction.packaging import package_trade_positions
    from domains.construction.parser_onlv import parse_onlv
    from domains.construction.supplier_match import rank_suppliers_for_package_set
    from spec.contracts.supplier import Supplier, SupplierSource

    parsed = parse_onlv(path, source_document_id="demo_seed")
    tender = parsed.tender
    pkg_set = package_trade_positions(tender)
    supplier_models = [
        Supplier(
            supplier_id=s["supplier_id"],
            name=s["name"],
            email=s["email"],
            trades=s["trades"],
            city=s.get("city"),
            postal_code=s.get("postal_code"),
            source=SupplierSource.UPLOADED_LIST,
            active=True,
        )
        for s in suppliers
    ]
    matches = rank_suppliers_for_package_set(pkg_set, supplier_models)
    requests: list[dict] = []
    pos_by_number = {p.position_number: p for p in tender.positions}
    for pkg, pkg_matches in zip(pkg_set.packages, matches, strict=True):
        for m in pkg_matches:
            requests.append(
                {
                    "supplier_id": m.supplier_id,
                    "trade": pkg.trade.value if hasattr(pkg.trade, "value") else str(pkg.trade),
                    "disclosed": [
                        (
                            num,
                            float(pos_by_number[num].quantity),
                            pos_by_number[num].unit,
                            pos_by_number[num].kurztext,
                        )
                        for num in pkg.position_numbers
                    ],
                }
            )
    return tender, requests


def build_reply_text(
    *,
    supplier_id: str,
    supplier_name: str,
    request_index: int,
    disclosed: list[tuple[str, float, str, str]],
    price_level: float = 1.0,
    omit_slot: int | None = None,
    omit_positions: set[str] | None = None,
) -> str:
    """One German supplier reply document, fixed columns.

    ``<POS> <MENGE> <EINHEIT> <EP> <GESAMT> <Kurztext …>`` — the OFFLINE
    model_call reads tokens[3] as the Einheitspreis.

    ``omit_slot`` (0..2) removes a deterministic ~1/3-share of positions so
    each supplier shows genuine "Nicht belegt" cells while every position
    keeps >= 2 quotes (slots are disjoint). ``omit_positions`` forces extra
    omissions.
    """
    omitted = set(omit_positions or set())
    if omit_slot is not None:
        bucket = [
            p
            for p, _q, _u, _k in disclosed
            if int(hashlib.sha256(p.encode("utf-8")).hexdigest()[:4], 16) % 3 == omit_slot
        ]
        omitted.update(bucket[: max(3, len(disclosed) // 80)])
    if len(omitted) >= len(disclosed):
        omitted = set()
    lines = []
    for pos, qty, unit, kurztext in disclosed:
        if pos in omitted:
            continue
        ep = base_price(pos, unit) * price_level
        # ~1-in-25 positions: a clear outlier price — the Preisspiegel renders
        # the "Ausreißer" badge when a price exceeds 2x the quoted median.
        if int(hashlib.sha256(f"{supplier_id}|{pos}".encode()).hexdigest()[:4], 16) % 25 == 0:
            ep = round(ep * 2.3, 2)
        total = qty * ep
        lines.append(
            f"{pos}  {format_qty(qty)}  {unit}  {format_ep(ep)}  {format_ep(total)}  {kurztext}"
        )
    body = "\n".join(lines)
    return (
        "# DOCLING_EXPORT v1\n"
        f"source_document_id: src_pdf_{supplier_id}_q{request_index}\n"
        "source_format: pdf\n"
        "\n"
        "---- page 1 ----\n"
        f"{supplier_name} — Angebot Nr. {2026}-{100 + request_index}\n"
        f"Projekt: Certus Demoprojekt | Gültig bis 30.09.2026\n"
        "Pos.  Menge  EH  EP  Gesamt  Bezeichnung\n"
        f"{body}\n"
    )
