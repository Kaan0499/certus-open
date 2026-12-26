"""demo_seed.py — seed the "Alpenbau Demo GmbH" tenant with synthetic data.

Phase 3 of the DEMO-READY goal. Prerequisites:
  * the backend runs in deterministic mode:
        python scripts/dev_backend_deterministic.py
  * an .onlv file that parses cleanly (default: the synthetic demo tender
    datasets/onlv_samples/demo/CERTUS-DEMO-LV.onlv).

What it does (all over the real HTTP API, nothing fabricated server-side):
  1. Register the demo owner ("Alpenbau Demo GmbH") or reuse the existing
     account (409 -> login). The tenant name comes from the register name.
  2. Upload the real tender -> pipeline.
  3. Seed realistic Austrian suppliers into the /suppliers directory AND
     pass the same list inline to /run (dispatch).
  4. Generate DETERMINISTIC, realistic supplier replies: one German reply
     document per dispatched request, fixed columns
     "<POS> <MENGE> <EINHEIT> <EP> <GESAMT> <Kurztext>", supplier-specific
     price level, a few deliberately omitted positions per request (real
     gaps — never invented), ~1-in-20 low-confidence lines (the OFFLINE
     model_call derives the flags; see dev_backend_deterministic.py).
  5. POST the replies -> T05..T07 -> report stage/coverage/KO summary.
  6. Write every reply text to scripts/demo_data/replies/ so the UI demo
     can paste them (bundle file for the one-paste UI flow).

With ``--skip-replies`` steps 4-6 are skipped entirely: the pipeline stays at
stage DISPATCHED and the supplier replies can be ingested LIVE in the UI
("Antworten der Lieferanten einlesen").

The in-process replay (parse -> package -> match -> dispatch with the SAME
supplier list) learns the per-request disclosed positions; the API dispatch
order is deterministic and identical, so request_ids map 1:1 by order.

KO rehearsal (--ko): uploads the tender a second time with ONE package served
by a single supplier whose reply omits one position -> the real compliance
gate must HALT (COMPLETENESS_UNPRICED_MANDATORY) and block export.

DE tenant (--market de or --tenant musterbau): seeds the German "Musterbau GmbH"
demo tenant (demo@musterbau.example.com, market=de) with a small German supplier
roster and runs the SAME deterministic demo LV + reply flow. Without a flag
the Austrian "Alpenbau Demo GmbH" seeding runs exactly as before.

Usage:
    python scripts/demo_seed.py [--file <path.onlv>] [--ko]
    python scripts/demo_seed.py --market de        # Musterbau (DE)
    python scripts/demo_seed.py --tenant musterbau    # same as --market de
    python scripts/demo_seed.py --skip-replies     # dispatch only, replies LIVE
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
for _f in list(sys.meta_path):
    if "certus_0_0_1_finder" in type(_f).__module__:
        sys.meta_path.remove(_f)

import httpx  # noqa: E402

API = "http://127.0.0.1:8000/api/v1"
DEFAULT_FILE = ROOT / "datasets" / "onlv_samples" / "demo" / "CERTUS-DEMO-LV.onlv"
REPLY_DIR = ROOT / "scripts" / "demo_data" / "replies"


def resolve_demo_tender() -> Path:
    """The synthetic demo tender shipped with the repo."""
    return DEFAULT_FILE


DEMO_OWNER = {
    "name": "Alpenbau Demo GmbH",
    "email": "demo@alpenbau-demo.example.com",
    "password": "Alpenbau-Demo-2026!",
}

#: Realistic Austrian SME supplier roster. supplier_id values are stable so
#: re-seeding is idempotent; trades are filled dynamically per package below.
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

#: Per-supplier price level relative to the position base price (deterministic
#: demo: some suppliers are cheaper, one is dear, occasional outlier).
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

#: German SME supplier roster for the Musterbau demo (same template shape as the
#: Austrian roster; stable supplier_id values keep re-seeding idempotent).
MUSTERBAU_SUPPLIER_TEMPLATES = [
    {
        "supplier_id": "sup-adlox",
        "name": "Adlox Holzbau GmbH",
        "email": "angebote@adlox-holzbau.example.com",
        "city": "Augsburg",
        "postal_code": "86150",
    },
    {
        "supplier_id": "sup-bergolin",
        "name": "Bergolin Bauunternehmung KG",
        "email": "office@bergolin-bau.example.com",
        "city": "München",
        "postal_code": "80331",
    },
    {
        "supplier_id": "sup-lindwyr",
        "name": "Lindwyr Hochbau GmbH & Co. KG",
        "email": "preise@lindwyr-hochbau.example.com",
        "city": "Nürnberg",
        "postal_code": "90402",
    },
    {
        "supplier_id": "sup-schnordex",
        "name": "Schnordex Bau Süd GmbH",
        "email": "info@schnordex-bau-sued.example.com",
        "city": "Musterstadt",
        "postal_code": "00000",
    },
]

#: Price levels for the German roster (same semantics as PRICE_LEVEL).
MUSTERBAU_PRICE_LEVEL = {
    "sup-adlox": 0.96,
    "sup-bergolin": 1.04,
    "sup-lindwyr": 0.92,
    "sup-schnordex": 1.08,
}

#: Demo tenants (P1d): market -> owner account + supplier roster. The DEFAULT
#: stays the Austrian Alpenbau world; ``--market de`` selects the Musterbau one.
# TODO(P1e): the dedicated Musterbau GAEB Leistungsverzeichnis arrives in a later
# task and will live in scripts/demo_data/ — until then both tenants run the
# same deterministic demo LV + reply flow.
TENANTS = {
    "at": {
        "name": DEMO_OWNER["name"],
        "email": DEMO_OWNER["email"],
        "password": DEMO_OWNER["password"],
        "market": "at",
        "suppliers": SUPPLIER_TEMPLATES,
        "price_levels": PRICE_LEVEL,
        "projekt": "Alpenbau Demo",
    },
    "de": {
        "name": "Musterbau GmbH",
        "email": "demo@musterbau.example.com",
        "password": "Musterbau-Demo-2026!",
        "market": "de",
        "suppliers": MUSTERBAU_SUPPLIER_TEMPLATES,
        "price_levels": MUSTERBAU_PRICE_LEVEL,
        "projekt": "Musterbau GmbH (Demo)",
    },
}

#: Money shape for the fixed reply columns.
_AUSTRIAN_AMOUNT = re.compile(r"^\d{1,3}(?:\.\d{3})*,\d{2}$")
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
    # round to a realistic Austrian quote (2 decimals, no random cents tail)
    return round(value, 2)


def format_ep(value: float) -> str:
    """Austrian comma money: 1234,56."""
    return f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def format_qty(value: float) -> str:
    """Quantity as written in a supplier quote: Austrian, 3 decimals."""
    return f"{value:,.3f}".replace(",", "X").replace(".", ",").replace("X", ".")


# ---------------------------------------------------------------------------
# In-process replay: learn packages + per-request disclosed positions.
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Reply generation (deterministic, realistic, per-request)
# ---------------------------------------------------------------------------


def build_reply_text(
    *,
    supplier_id: str,
    supplier_name: str,
    request_index: int,
    disclosed: list[tuple[str, float, str, str]],
    price_level: float = 1.0,
    omit_slot: int | None = None,
    omit_positions: set[str] | None = None,
    projekt: str = "Alpenbau Demo",
) -> str:
    """One German supplier reply document, fixed columns.

    ``<POS> <MENGE> <EINHEIT> <EP> <GESAMT> <Kurztext …>`` — the OFFLINE
    model_call reads tokens[3] as the Einheitspreis (see
    scripts/run_stack_native.py::_line_unit_price).

    ``omit_slot`` (0..2) removes a deterministic ~1/3-share of positions so
    each supplier shows genuine "Nicht belegt" cells while every position
    keeps >= 2 quotes (slots are disjoint). ``omit_positions`` forces extra
    omissions (KO rehearsal: exactly one position).
    """
    omitted = set(omit_positions or set())
    if omit_slot is not None:
        bucket = [
            p
            for p, _q, _u, _k in disclosed
            if int(hashlib.sha256(p.encode("utf-8")).hexdigest()[:4], 16) % 3 == omit_slot
        ]
        # keep the visible gap share modest (~1-2% of the request)
        omitted.update(bucket[: max(3, len(disclosed) // 80)])
    if len(omitted) >= len(disclosed):
        omitted = set()
    lines = []
    for pos, qty, unit, kurztext in disclosed:
        if pos in omitted:
            continue
        ep = base_price(pos, unit) * price_level
        # ~1-in-25 positions: a clear outlier price (deterministic, per
        # supplier) — the Preisspiegel renders the "Ausreißer" badge when a
        # price exceeds 2x the median of the quoted prices.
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
        # Docling layout: the page marker PRECEDES the block content (exactly
        # like the real reply fixtures). Putting the letterhead before the
        # marker created a second page-1 block that shadowed the first three
        # position lines in T05's citation resolution.
        "---- page 1 ----\n"
        f"{supplier_name} — Angebot Nr. {2026}-{100 + request_index}\n"
        f"Projekt: {projekt} | Gültig bis 30.09.2026\n"
        "Pos.  Menge  EH  EP  Gesamt  Bezeichnung\n"
        f"{body}\n"
    )


# ---------------------------------------------------------------------------
# HTTP helpers (real API)
# ---------------------------------------------------------------------------


class DemoApi:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=API, timeout=httpx.Timeout(300.0, connect=15.0))

    def ensure_user(self, owner: dict | None = None) -> dict:
        owner = owner or DEMO_OWNER
        r = self.client.post(
            "/auth/register",
            json={
                "name": owner["name"],
                "email": owner["email"],
                "password": owner["password"],
                "market": owner.get("market", "at"),
            },
        )
        if r.status_code == 409:
            r = self.client.post(
                "/auth/login",
                json={"email": owner["email"], "password": owner["password"]},
            )
        r.raise_for_status()
        return r.json()

    def seed_suppliers(self, suppliers: list[dict]) -> list[dict]:
        """POST each supplier; returns the server-assigned records (POST order)."""
        created: list[dict] = []
        for s in suppliers:
            body = {k: v for k, v in s.items() if k not in ("supplier_id",)}
            r = self.client.post("/suppliers", json=body)
            if r.status_code in (200, 201):
                created.append(r.json().get("supplier", r.json()))
                continue
            if r.status_code == 409:
                # already exists — fetch the directory and reuse its ids
                lst = self.client.get("/suppliers")
                lst.raise_for_status()
                created.append(next(x for x in lst.json()["suppliers"] if x["name"] == s["name"]))
                continue
            r.raise_for_status()
        return created

    def upload(self, path: Path) -> dict | None:
        with open(path, "rb") as fh:
            r = self.client.post(
                "/tenders/upload",
                files={"file": (path.name, fh, "application/xml")},
            )
        if r.status_code == 409:
            # Duplicate-upload guard: this exact file (same SHA-256) is already
            # in the org — an idempotent re-run of the demo seeder. The seeded
            # pipeline state exists; skip instead of failing the chain.
            return None
        r.raise_for_status()
        return r.json()

    def run(self, pipeline_id: str, body: dict) -> dict:
        r = self.client.post(f"/pipelines/{pipeline_id}/run", json=body)
        if r.status_code >= 400:
            raise RuntimeError(f"run failed ({r.status_code}): {r.text[:400]}")
        return r.json()

    def status(self, pipeline_id: str) -> dict:
        r = self.client.get(f"/pipelines/{pipeline_id}/status")
        r.raise_for_status()
        return r.json()

    def preisspiegel(self, tender_id: str) -> dict:
        r = self.client.get(f"/tenders/{tender_id}/preisspiegel")
        r.raise_for_status()
        return r.json()

    def report(self, pipeline_id: str) -> dict:
        r = self.client.get(f"/pipelines/{pipeline_id}/report")
        r.raise_for_status()
        return r.json()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def make_suppliers(tender, requests_info: list[dict]) -> list[dict]:
    """Two suppliers per package trade (one for the smallest package when
    ``single_trade`` is given) — realistic and competitive."""
    trades = []
    for req in requests_info:
        if req["trade"] not in trades:
            trades.append(req["trade"])
    suppliers = []
    used = set()
    _template_by_id = {t["supplier_id"]: t for t in SUPPLIER_TEMPLATES}
    for i, trade in enumerate(trades):
        pair = [
            SUPPLIER_TEMPLATES[(i * 2) % len(SUPPLIER_TEMPLATES)],
            SUPPLIER_TEMPLATES[(i * 2 + 1) % len(SUPPLIER_TEMPLATES)],
        ]
        for t in pair:
            sid = t["supplier_id"]
            if sid in used:
                sid = f"{sid}-{trade.lower()[:3]}"
                t = {**t, "supplier_id": sid}
            used.add(sid)
            suppliers.append({**t, "trades": [trade]})
    return suppliers


def run_seed(
    path: Path,
    *,
    ko: bool = False,
    market: str = "at",
    skip_replies: bool = False,
) -> None:
    tenant = TENANTS.get(market, TENANTS["at"])
    templates = tenant["suppliers"]
    api = DemoApi()
    user = api.ensure_user(tenant)
    print(
        f"[demo] tenant user ready: {user['user']['email']} "
        f"(role {user['user'].get('role')}, market {tenant['market']})"
    )

    from domains.construction.packaging import package_trade_positions
    from domains.construction.parser_onlv import parse_onlv

    parsed = parse_onlv(path, source_document_id="demo_seed")
    pkg_set = package_trade_positions(parsed.tender)
    trades = sorted(
        {p.trade.value if hasattr(p.trade, "value") else str(p.trade) for p in pkg_set.packages}
    )
    print(
        f"[demo] tender: {parsed.tender.title!r} — {len(parsed.tender.positions)} positions, "
        f"{len(pkg_set.packages)} packages: {', '.join(trades)}"
    )
    if pkg_set.unassigned:
        print(
            f"[demo] WARNING: {len(pkg_set.unassigned)} positions unassigned by T02 "
            f"(the gate would halt) — {pkg_set.unassigned[:4]}"
        )

    # Two suppliers per package trade (one when --ko: a single supplier lets a
    # deliberately omitted position become a genuine R1 KO). The KO supplier
    # is a DEDICATED template (index offset 3) so it never collides with the
    # happy-path roster (template 0..2). A used-set dedupes ids when a roster
    # is smaller than the index space (Musterbau roster: 4 templates).
    suppliers_per_trade = 1 if ko else 3
    ko_offset = 3 if ko else 0
    base_suppliers = []
    used: set[str] = set()
    for i, trade in enumerate(trades):
        for k in range(suppliers_per_trade):
            t = templates[(i * suppliers_per_trade + k + ko_offset) % len(templates)]
            sid = t["supplier_id"]
            if sid in used:
                sid = f"{sid}-{trade.lower()[:3]}"
                t = {**t, "supplier_id": sid}
            used.add(sid)
            base_suppliers.append({**t, "trades": [trade]})

    # ---- upload (idempotency gate: 409 => already seeded, nothing to do) ---
    upload = api.upload(path)
    if upload is None:
        print(
            f"[demo] {path.name} ist bereits in dieser Organisation gesät "
            "(409 identischer Upload) — Demo-Zustand vorhanden, nichts zu tun."
        )
        return
    pipeline_id = upload["pipeline_id"]
    print(
        f"[demo] uploaded {path.name} -> pipeline {pipeline_id} "
        f"(stage {upload['stage']}, {upload['position_count']} positions)"
    )

    # ---- seed the supplier directory --------------------------------------
    directory = api.seed_suppliers(base_suppliers)  # server-assigned ids, POST order
    print(f"[demo] seeded {len(directory)} suppliers into the directory")
    # The RUN uses the server-assigned identities (same order as the replay
    # used with the template ids — dispatch order is identical either way).
    run_suppliers = [
        dict(s, supplier_id=d["supplier_id"])
        for s, d in zip(base_suppliers, directory, strict=True)
    ]
    _, requests = replay_tender(path, run_suppliers)
    print(
        f"[demo] dispatch replay: {len(requests)} requests "
        f"({len(trades)} packages, ~{suppliers_per_trade} supplier(s) each)"
    )

    # ---- run (dispatch) ----------------------------------------------------
    st = api.run(pipeline_id, {"suppliers": run_suppliers})
    print(f"[demo] dispatch run -> stage {st['stage']}, {st['request_count']} requests sent")
    request_ids = st["request_ids"]

    # ---- optional stop: dispatch only, replies get ingested LIVE -----------
    if skip_replies:
        if ko:
            print(
                "[demo] HINWEIS: --ko wird mit --skip-replies ignoriert "
                "(der KO-Pfad braucht Antworten)."
            )
        print(
            "[demo] --skip-replies: keine synthetischen Antworten erzeugt/gepostet — "
            f"die Pipeline bleibt auf Stage {st['stage']} (DISPATCHED) stehen."
        )
        print(
            "[demo] Antworten können jetzt LIVE in der UI über "
            '"Antworten der Lieferanten einlesen" hochgeladen werden.'
        )
        print(f"[demo] pipeline_id={pipeline_id} (tender_id={upload.get('tender_id')})")
        return

    # ---- generate + post replies ------------------------------------------
    assert len(request_ids) == len(requests), (
        f"request count mismatch: api {len(request_ids)} vs replay {len(requests)}"
    )
    REPLY_DIR.mkdir(parents=True, exist_ok=True)
    bundle_lines = [
        f"# CERTUS DEMO — Antworten-Bündel ({tenant['name']})",
        "#",
        "# Jede Antwort beginnt mit: ---- ANFRAGE <request_id> ----",
    ]
    level_by_id = {
        s["supplier_id"]: tenant["price_levels"].get(base["supplier_id"], 1.0)
        for base, s in zip(base_suppliers, run_suppliers, strict=True)
    }
    # KO rehearsal: the single supplier's reply omits exactly ONE position.
    ko_omit: set[str] = set()
    if ko and requests:
        ko_omit = {requests[0]["disclosed"][0][0]}
    replies = []
    for idx, request_id in enumerate(request_ids):
        info = requests[idx]
        text = build_reply_text(
            supplier_id=info["supplier_id"],
            supplier_name=next(
                s["name"] for s in run_suppliers if s["supplier_id"] == info["supplier_id"]
            ),
            request_index=idx,
            disclosed=info["disclosed"],
            price_level=level_by_id.get(info["supplier_id"], 1.0),
            omit_slot=None if ko else (idx % 3),
            omit_positions=ko_omit if ko else None,
            projekt=tenant["projekt"],
        )
        (REPLY_DIR / f"{request_id}.txt").write_text(text, encoding="utf-8")
        bundle_lines.append(f"\n---- ANFRAGE {request_id} ----\n{text}")
        replies.append({"request_id": request_id, "text_export": text})
    (REPLY_DIR / "antworten-buendel.txt").write_text("\n".join(bundle_lines), encoding="utf-8")
    print(f"[demo] wrote {len(replies)} reply documents to {REPLY_DIR}")

    st = api.run(pipeline_id, {"replies": replies})
    print(f"[demo] replies run -> stage {st['stage']}, halted={st.get('halted')}")
    if st.get("halted"):
        report = api.report(pipeline_id)
        kos = [v for v in report.get("violations", []) if v.get("severity") == "KO"]
        print(f"[demo] GATE HALTED with {len(kos)} KO violation(s):")
        for v in kos[:10]:
            print(
                f"        {v['code']} {v.get('position_number', '')} — {v.get('message', '')[:80]}"
            )
    else:
        ps = api.preisspiegel(upload["tender_id"] or pipeline_id)
        coverage = ps.get("preisspiegel", {}).get("coverage")
        print(f"[demo] stage {st['stage']} — Preisspiegel coverage {coverage}")

    print(f"[demo] pipeline_id={pipeline_id} (tender_id={upload.get('tender_id')})")


def main() -> None:
    import argparse

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--file", default=None)
    ap.add_argument("--ko", action="store_true", help="also rehearse the KO path")
    ap.add_argument(
        "--skip-replies",
        action="store_true",
        help=(
            "synthetische Antworten überspringen — die Pipeline bleibt auf "
            "DISPATCHED; Antworten live in der UI einlesen"
        ),
    )
    ap.add_argument(
        "--market",
        default=None,
        choices=sorted(TENANTS),
        help="demo tenant market (default: at / Alpenbau; de = Musterbau GmbH)",
    )
    ap.add_argument(
        "--tenant",
        default=None,
        choices=["alpenbau", "musterbau"],
        help="tenant alias (musterbau == --market de)",
    )
    args = ap.parse_args()
    market = args.market
    if args.tenant is not None:
        market = {"alpenbau": "at", "musterbau": "de"}[args.tenant]
    path = Path(args.file) if args.file else resolve_demo_tender()
    if not path.exists():
        sys.exit(f"file not found: {path}")
    run_seed(path, ko=args.ko, market=market or "at", skip_replies=args.skip_replies)


if __name__ == "__main__":
    main()
