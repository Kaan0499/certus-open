"""WS-S4 golden-file regression guard.

Locks the current correct parser behaviour:

- The 5 real public .ONLV files are locked at the STRUCTURAL SCAN level
  (``scan_real_a2063``) — the surface T01 is proven against.
- EVERY real file's FULL-PARSE outcome is also pinned: theurl and knauf must
  parse fully with identical canonical digests (theurl's stichwort-only
  Z-Positionen now map through the ingest normalization / adapter layer,
  N1), and bauder / metz / domico must still escalate with their
  frozen-contract reason (their few remaining positions carry no
  quantity/unit anywhere in the source — the adapter's safety line never
  fabricates one). A file that stops escalating, escalates for a new
  reason, or silently alters its parse fails loudly.
- The synthetic fixture tenders are locked at FULL PARSE level, so any
  dropped / reordered / altered position fails loudly.

Regenerate (only when a change is INTENTIONAL and reviewed) via
``tests/golden/generate_golden.py``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent.parent
import sys

sys.path.insert(0, str(ROOT))

from domains.construction.parser_onlv import parse_onlv, scan_real_a2063
from tests.golden.generate_golden import (
    FIXTURE_FILES,
    PUBLIC,
    REAL_FILES,
    _canonical_scan,
    _canonical_tender,
    _digest,
)

GOLDEN_PATH = ROOT / "tests" / "golden" / "golden_onlv.json"


@pytest.fixture(scope="module")
def golden() -> dict:
    data = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
    assert data["files"], "golden_onlv.json is empty - run generate_golden.py"
    return data["files"]


@pytest.mark.parametrize("name", sorted(REAL_FILES))
def test_real_scan_matches_golden_digest(name, golden):
    rel = REAL_FILES[name]
    scan = scan_real_a2063(PUBLIC / rel, source_document_id=f"golden_{name}")
    payload = _canonical_scan(scan)
    actual = _digest(payload)
    assert name in golden, f"{name} not locked in golden_onlv.json"
    assert actual == golden[name]["digest"], (
        f"scan output for {rel} diverged from the locked golden snapshot.\n"
        f"  golden digest : {golden[name]['digest']}\n"
        f"  actual digest : {actual}\n"
        f"  golden positions: {golden[name]['position_count']}, "
        f"actual: {payload['position_count']}\n"
        "If this divergence is INTENTIONAL (reviewed parser change), regenerate "
        "via: .venv/Scripts/python.exe tests/golden/generate_golden.py"
    )


@pytest.mark.parametrize("name", sorted(REAL_FILES))
def test_real_full_parse_outcome_still_locked(name, golden):
    """Every real file's full-parse outcome must match the pin:
    escalate-with-reason, or parse-fully-with-identical-digest."""
    rel = REAL_FILES[name]
    expected = golden[name].get("full_parse")
    assert expected is not None, f"golden entry for {name} missing full_parse pin"
    try:
        result = parse_onlv(PUBLIC / rel, source_document_id=f"golden_{name}")
    except Exception as exc:
        if expected != "escalates":
            raise AssertionError(
                f"{rel} escalated but golden pins full_parse={expected!r}: {exc}"
            ) from exc
        pinned = golden[name]["escalation_reason"]
        msg = str(exc)
        assert pinned.lower() in msg.lower(), (
            f"{rel} escalated with a NEW reason - update the pin.\n"
            f"  pinned : {pinned}\n  actual : {msg[:200]}"
        )
        assert type(exc).__name__ == golden[name]["escalated_as"]
        return
    assert expected == "ok", (
        f"{rel} parsed fully but golden pins full_parse={expected!r} "
        "(it was expected to escalate) - update the pin"
    )
    payload = _canonical_tender(result.tender)
    actual = _digest(payload)
    assert actual == golden[name]["full_parse_digest"], (
        f"full parse of {rel} diverged from its locked digest.\n"
        f"  golden digest : {golden[name]['full_parse_digest']}\n"
        f"  actual digest : {actual}\n"
        f"  golden positions: {golden[name]['full_parse_position_count']}, "
        f"actual: {payload['position_count']}"
    )


@pytest.mark.parametrize("name", sorted(FIXTURE_FILES))
def test_fixture_parse_matches_golden_digest(name, golden):
    rel = FIXTURE_FILES[name]
    result = parse_onlv(ROOT / rel, source_document_id=f"golden_{name}")
    payload = _canonical_tender(result.tender)
    actual = _digest(payload)
    assert name in golden, f"{name} not locked in golden_onlv.json"
    assert actual == golden[name]["digest"], (
        f"parse output for {rel} diverged from the locked golden snapshot.\n"
        f"  golden digest : {golden[name]['digest']}\n"
        f"  actual digest : {actual}\n"
        f"  golden positions: {golden[name]['position_count']}, "
        f"actual: {payload['position_count']}\n"
        "If this divergence is INTENTIONAL (reviewed parser change), regenerate "
        "via: .venv/Scripts/python.exe tests/golden/generate_golden.py"
    )


@pytest.mark.parametrize("name", sorted(REAL_FILES))
def test_real_position_counts_still_locked(name, golden):
    """The headline data-phase counts must never silently move."""
    expected = golden[name]["position_count"]
    scan = scan_real_a2063(PUBLIC / REAL_FILES[name], source_document_id=f"golden_{name}")
    assert scan.position_count == expected
