"""WS-S4 golden-file generator.

Locks the CURRENT correct parser behaviour:

- The 5 real public .ONLV files are locked at the STRUCTURAL SCAN level
  (``scan_real_a2063``) — the surface T01 is proven against.
- EVERY real file's FULL-PARSE outcome is also pinned: 4 of 5 files
  (theurl, bauder, metz, domico) escalate with a frozen-contract reason
  (empty langtext / empty unit) — that fail-loud escalation is the CORRECT
  behaviour and is pinned per-file with its reason; knauf parses fully and
  its full-parse canonical digest is locked. Any change of outcome (a file
  that stops escalating, escalates for a new reason, or silently alters its
  parse) fails loudly.
- The synthetic fixture tenders are locked at FULL PARSE level.

The digest excludes volatile fields (tender_id, timestamps) and is stable
across runs.

Regenerate (only when a change is INTENTIONAL and reviewed):
    .venv/Scripts/python.exe tests/golden/generate_golden.py
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
import sys

sys.path.insert(0, str(ROOT))

from domains.construction.parser_onlv import parse_onlv, scan_real_a2063
from spec.contracts.tender import ItemType

PUBLIC = ROOT / "datasets" / "onlv_samples" / "public"

REAL_FILES: dict[str, str] = {
    "theurl": "abk/hb-022-abk-020-theurl-entwurf-1.onlv",
    "bauder": "abk/bauder_onlv_extracted/MUSTER-BAUDER ALLE ONLV.onlv",
    "knauf": "abk/knauf_extracted/hb-023_abk-023-knauf_a2063.onlv",
    "metz": "abk/metz_extracted/ht-013_abk-eds-019-metz-connect_a2063.onlv",
    "domico": "lb_libraries/domico_extracted/hb-021_abk-017-domico_a2063.onlv",
}

#: Real files whose full contract-mapping parse is EXPECTED to escalate
#: (fail-loud) — keyed by the pinned reason substring that MUST appear in
#: the raised error. Verified at BUILD time, asserted at TEST time.
#:
#: theurl used to be pinned here ("empty langtext") but the ingest
#: normalization / adapter layer (format-normalization) now maps its
#: stichwort-only Z-Positionen into the canonical shape, so it parses fully
#: and its digest is locked instead (N1). bauder/metz/domico still escalate:
#: their few remaining positions carry NO quantity/unit anywhere in the
#: source document — the safety line forbids fabricating one.
EXPECTED_ESCALATION: dict[str, str] = {
    "bauder": "Position.unit='<empty>'",
    "metz": "Position.unit='<empty>'",
    "domico": "Position.unit='<empty>'",
}

FIXTURE_FILES: dict[str, str] = {
    "e2e_ko_r1": "tests/fixtures/onlv/e2e_ko_r1_unpriced.onlv",
    "multi_level": "tests/fixtures/onlv/multi_level.onlv",
}

GOLDEN_PATH = ROOT / "tests" / "golden" / "golden_onlv.json"


def _canonical_position(pos) -> dict:
    """Stable per-position digest (no tender_id / timestamps)."""
    return {
        "number": pos.position_number,
        "ordinal": pos.ordinal,
        "group_path": list(pos.group_path),
        "kurztext": str(pos.kurztext),
        "quantity": str(pos.quantity),
        "unit": pos.unit,
        "item_type": pos.item_type.value if hasattr(pos.item_type, "value") else str(pos.item_type),
        "is_z": pos.is_z_position,
        "lb_reference": pos.lb_reference,
        "index": pos.index,
        "zuschlag_basis": pos.zuschlag_basis,
        "zuschlag_percent": str(pos.zuschlag_percent) if pos.zuschlag_percent is not None else None,
    }


def _canonical_tender(tender) -> dict:
    nodes = sorted(
        (list(n.path), n.level.value if hasattr(n.level, "value") else str(n.level), n.bezeichnung)
        for n in tender.hierarchy.nodes
    )
    positions = sorted(
        (_canonical_position(p) for p in tender.positions),
        key=lambda d: d["number"],
    )
    return {
        "title": tender.title,
        "auftraggeber": tender.auftraggeber,
        "currency": tender.currency,
        "price_status": tender.price_status.value
        if hasattr(tender.price_status, "value")
        else str(tender.price_status),
        "onlv_version": tender.onlv_version,
        "umsatzsteuer_percent": str(tender.umsatzsteuer_percent),
        "hierarchy_nodes": nodes,
        "position_count": len(positions),
        "item_type_counts": {
            t.value if hasattr(t, "value") else str(t): sum(
                1
                for p in positions
                if p["item_type"] == (t.value if hasattr(t, "value") else str(t))
            )
            for t in ItemType
        },
        "positions": positions,
    }


def _canonical_scan(scan) -> dict:
    """Structural digest of a real-file scan (ground-truth surface)."""
    lgs = sorted(scan.lgs)
    ulgs = sorted(scan.ulgs)
    pos_keys = sorted(
        (
            p.lg_nr,
            p.ulg_nr,
            p.gtnr_nr,
            p.ftnr or "",
            p.stichwort,
            p.einheit,
            p.lvmenge,
            p.pzzv or "",
            p.herkunftskennzeichen or "",
        )
        for p in scan.positions
    )
    return {
        "onlv_version": scan.onlv_version,
        "programmsystem": scan.programmsystem,
        "title": scan.title,
        "title_element": scan.title_element,
        "auftraggeber": scan.auftraggeber,
        "currency": scan.currency,
        "body_element": scan.body_element,
        "lg_count": len(lgs),
        "ulg_count": len(ulgs),
        "position_count": scan.position_count,
        "lgs": lgs,
        "ulgs": ulgs,
        "positions": pos_keys,
    }


def _digest(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _full_parse_outcome(rel: str, name: str) -> dict:
    """Pin the current full-parse outcome for a real file.

    Returns the golden entry fragment; raises if the pinned expectation is
    NOT met, so a stale pin is caught at BUILD time, not by a confusing
    test failure.
    """
    try:
        result = parse_onlv(PUBLIC / rel, source_document_id=f"golden_{name}")
    except Exception as exc:
        if name not in EXPECTED_ESCALATION:
            raise AssertionError(
                f"{rel} now escalates at full-parse but has no pin: {exc}"
            ) from exc
        pinned = EXPECTED_ESCALATION[name]
        msg = str(exc)
        if pinned.lower() not in msg.lower():
            raise AssertionError(
                f"{rel} escalated with a NEW reason - update the pin.\n"
                f"  pinned : {pinned}\n  actual : {msg[:200]}"
            ) from exc
        return {
            "full_parse": "escalates",
            "escalation_reason": pinned,
            "escalated_as": type(exc).__name__,
        }
    else:
        if name in EXPECTED_ESCALATION:
            raise AssertionError(
                f"{rel} no longer escalates at full-parse - the pin is stale; "
                "update generate_golden.py (remove the pin, lock the digest)"
            )
        payload = _canonical_tender(result.tender)
        # Namespaced keys: MUST NOT be bare "digest"/"position_count" —
        # entry.update() would clobber the scan digest (the bug that made
        # knauf's golden hold the full-parse digest instead of the scan one).
        return {
            "full_parse": "ok",
            "full_parse_digest": _digest(payload),
            "full_parse_position_count": payload["position_count"],
        }


def build() -> dict:
    golden: dict[str, dict] = {}
    for name, rel in REAL_FILES.items():
        scan = scan_real_a2063(PUBLIC / rel, source_document_id=f"golden_{name}")
        payload = _canonical_scan(scan)
        entry = {
            "mode": "scan",
            "source": rel,
            "digest": _digest(payload),
            "position_count": payload["position_count"],
            "onlv_version": payload["onlv_version"],
        }
        entry.update(_full_parse_outcome(rel, name))
        golden[name] = entry
    for name, rel in FIXTURE_FILES.items():
        result = parse_onlv(ROOT / rel, source_document_id=f"golden_{name}")
        payload = _canonical_tender(result.tender)
        golden[name] = {
            "mode": "full_parse",
            "source": rel,
            "digest": _digest(payload),
            "position_count": payload["position_count"],
            "item_type_counts": payload["item_type_counts"],
            "onlv_version": payload["onlv_version"],
        }
    return {"files": golden}


def main() -> None:
    golden = build()
    GOLDEN_PATH.write_text(json.dumps(golden, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {GOLDEN_PATH} ({len(golden['files'])} files locked)")


if __name__ == "__main__":
    main()
