"""Validate the synthetic corpus against the REAL parsers (mandatory, WS-4a).

This script does NOT trust its own labels.  It runs:

* ``domains.construction.parser_onlv.parse_onlv`` on EVERY .ONLV fixture:
    - expected_parse == "ok"       -> must parse cleanly; position count must
                                      match the catalog; every position must be
                                      unique and hang under a declared ULG.
    - expected_parse == "malformed"-> must raise an ``ONLVError`` subclass OR a
                                      contract-level ``pydantic.ValidationError``
                                      (the frozen contracts enforce quantity
                                      scale, unit length, duplicate numbers,
                                      Z-needs-langtext, Pauschal 1 PA).
* ``GroundedExtractorOutput`` (response_ingest/schema.py) on every
  expected_<name>.json:
    - must validate;
    - every citation must RESOLVE against the accompanying .txt via the real
      ``parse_docling_export`` and the snippet must match the resolved line;
    - every ``position_number`` must exist in the MASTER LV; Z-Positionen must
      be emitted with the canonical ``Z`` prefix (the Z-less form is NOT an LV
      position);
    - supplier arithmetic is cross-checked: for "match" fixtures
      sum(quantity x unit_price) == stated_total; for "mismatch" fixtures the
      recorded delta must hold.

Any fixture that does NOT behave as its catalog label says is reported as FAIL.
Well-formed failures are fixed by editing the fixture generators, never the
parser.
"""

from __future__ import annotations

import json
import re
import sys
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # .worktrees/data-phase
sys.path.insert(0, str(ROOT))

from pydantic import ValidationError  # noqa: E402

from domains.construction.parser_onlv import (  # noqa: E402
    ONLVError,
    ONLVFieldError,
    ONLVMalformedError,
    ONLVSchemaError,
    parse_onlv,
)
from domains.construction.response_ingest.extractor import (  # noqa: E402
    parse_docling_export,
)
from domains.construction.response_ingest.schema import (  # noqa: E402
    GroundedExtractorOutput,
)
from spec.contracts.priced import line_total  # noqa: E402

ONLV_OUT = Path(__file__).resolve().parent
REPLIES_OUT = ONLV_OUT.parents[1] / "supplier_replies" / "synthetic"
MASTER_PATH = ONLV_OUT / "0001_master_hb_deep.onlv"

_RE_WS = re.compile(r"\s+")


def norm(s: str) -> str:
    return _RE_WS.sub(" ", s.strip().lower())


def snippet_matches(snippet: str, resolved: str) -> bool:
    return bool(snippet) and norm(snippet) in norm(resolved)


# ---------------------------------------------------------------------------
# 1. .ONLV corpus
# ---------------------------------------------------------------------------

def validate_onlv() -> list[str]:
    catalog = json.loads((ONLV_OUT / "synthetic_catalog.json").read_text("utf-8"))
    rows: list[str] = []
    ok = malformed = 0

    for entry in catalog["files"]:
        path = ONLV_OUT / entry["file"]
        expected = entry["expected_parse"]
        if expected == "ok":
            try:
                result = parse_onlv(path)
            except Exception as exc:  # noqa: BLE001 - report every failure class
                rows.append(
                    f"FAIL {entry['file']}: well-formed fixture RAISED "
                    f"{type(exc).__name__}: {exc}")
                continue
            count = len(result.tender.positions)
            mismatch = []
            if count != entry["position_count"]:
                mismatch.append(f"position_count {count} != catalog "
                                f"{entry['position_count']}")
            # Contract-level invariants (parser + frozen contracts already
            # enforce these, but we assert them explicitly for the record).
            numbers = result.tender.position_numbers
            if len(numbers) != len(set(numbers)):
                mismatch.append("duplicate position numbers")
            for p in result.tender.positions:
                if not result.tender.hierarchy.contains(p.group_path):
                    mismatch.append(f"{p.position_number} hangs under an "
                                    "undeclared ULG")
            if mismatch:
                rows.append(f"FAIL {entry['file']}: {'; '.join(mismatch)}")
            else:
                ok += 1
                rows.append(f"PASS {entry['file']}: {count} positions, "
                            f"hierarchy={len(result.tender.hierarchy.nodes)} nodes")
        else:  # malformed
            try:
                parse_onlv(path)
            except (ONLVError, ValidationError) as exc:
                malformed += 1
                rows.append(f"PASS {entry['file']}: raised {type(exc).__name__}")
            except Exception as exc:  # noqa: BLE001
                rows.append(
                    f"FAIL {entry['file']}: raised unexpected "
                    f"{type(exc).__name__}: {exc}")
            else:
                rows.append(f"FAIL {entry['file']}: malformed fixture parsed "
                            "cleanly")

    rows.append(f"ONLV summary: {ok}/{len([e for e in catalog['files'] if e['expected_parse'] == 'ok'])} "
                f"well-formed passed, "
                f"{malformed}/{len([e for e in catalog['files'] if e['expected_parse'] == 'malformed'])} "
                f"malformed raised as expected")
    return rows


# ---------------------------------------------------------------------------
# 2. Supplier replies (expected outputs + anchor resolution + arithmetic)
# ---------------------------------------------------------------------------

def validate_replies() -> list[str]:
    catalog = json.loads((REPLIES_OUT / "replies_catalog.json").read_text("utf-8"))
    master = parse_onlv(MASTER_PATH)
    lv_positions = set(master.tender.position_numbers)
    lv_by_number = {p.position_number: p for p in master.tender.positions}

    rows: list[str] = []
    passed = 0

    for entry in catalog["files"]:
        name = entry["file"].replace(".txt", "")
        txt_path = REPLIES_OUT / entry["file"]
        json_path = REPLIES_OUT / entry["expected_json"]
        problems: list[str] = []

        exp = json.loads(json_path.read_text("utf-8"))

        # -- schema gate --------------------------------------------------
        try:
            output = GroundedExtractorOutput.model_validate(exp)
        except Exception as exc:  # noqa: BLE001
            rows.append(f"FAIL {name}: expected JSON failed schema validation: {exc}")
            continue

        # -- parse the accompanying .txt with the REAL Docling parser ------
        try:
            source = parse_docling_export(txt_path.read_text("utf-8"))
        except Exception as exc:  # noqa: BLE001
            rows.append(f"FAIL {name}: .txt is not a valid Docling export: {exc}")
            continue

        # -- header consistency --------------------------------------------
        if exp["source_document_id"] != source.source_document_id:
            problems.append("source_document_id does not match .txt header")
        if exp["source_format"] != source.source_format.value:
            problems.append("source_format does not match .txt header")

        # -- declined invariant -------------------------------------------
        if output.quote.status.value == "declined" and (output.lines or output.unmapped):
            problems.append("declined quote carries lines/unmapped")

        # -- per-line checks ------------------------------------------------
        for line in exp["lines"]:
            pn = line["position_number"]
            # Z-normalisation trap: canonical Z-form only, Z-less form not an LV pos
            if pn is None:
                problems.append(f"line {line['raw_line_id']} has null position_number")
                continue
            if pn in lv_positions:
                if pn.startswith("Z") and pn[1:] in lv_positions:
                    problems.append(
                        f"line {line['raw_line_id']}: {pn} has a Z-less twin "
                        f"{pn[1:]} in the LV - not canonical")
                if not lv_by_number[pn].is_z_position and pn.startswith("Z"):
                    problems.append(
                        f"line {line['raw_line_id']}: {pn} is Z-prefixed but the "
                        "LV position is not a Z-Position")
            else:
                problems.append(
                    f"line {line['raw_line_id']}: position_number {pn!r} does not "
                    "exist in the master LV")

            cit = line.get("citation")
            if cit is not None:
                resolved = source.resolve(page=cit.get("page"), clause=cit.get("clause"))
                if resolved is None:
                    problems.append(
                        f"line {line['raw_line_id']}: citation "
                        f"{cit.get('page')}/{cit.get('clause')} does not resolve")
                elif not snippet_matches(cit.get("snippet") or "", resolved):
                    problems.append(
                        f"line {line['raw_line_id']}: snippet does not match "
                        f"resolved line {resolved!r}")

        for unm in exp["unmapped"]:
            cit = unm.get("citation")
            if cit is not None:
                resolved = source.resolve(page=cit.get("page"), clause=cit.get("clause"))
                if resolved is None:
                    problems.append(
                        f"unmapped {unm['raw_line_id']}: citation does not resolve")
                elif not snippet_matches(cit.get("snippet") or "", resolved):
                    problems.append(
                        f"unmapped {unm['raw_line_id']}: snippet mismatch")

        # -- supplier arithmetic (mirrors extractor._sum_grounded) ----------
        if entry["arith"] != "skip" and not problems:
            total = Decimal("0.00")
            counted = False
            for line in exp["lines"]:
                if line["quantity"] is not None:
                    total += line_total(Decimal(line["quantity"]),
                                        Decimal(line["unit_price"]))
                    counted = True
                elif line["line_total"] is not None:
                    total += Decimal(line["line_total"])
                    counted = True
            stated = Decimal(exp["quote"]["stated_total"]) \
                if exp["quote"]["stated_total"] is not None else None
            arith = entry["arith"]
            if arith == "match":
                if stated is None or not counted or total != stated:
                    problems.append(
                        f"arithmetic: computed {total} != stated {stated}")
            else:  # mismatch:<stated>-vs-<computed>
                _, rest = arith.split(":", 1)
                expected_stated, expected_computed = rest.split("-vs-", 1)
                if stated != Decimal(expected_stated) or total != Decimal(expected_computed):
                    problems.append(
                        f"arithmetic: computed {total} vs stated {stated} does not "
                        f"match recorded mismatch {arith}")

        if problems:
            rows.append(f"FAIL {name}: {'; '.join(problems)}")
        else:
            passed += 1
            rows.append(
                f"PASS {name}: {len(exp['lines'])} grounded lines, "
                f"{len(exp['unmapped'])} unmapped, "
                f"status={exp['quote']['status']}")

    rows.append(f"REPLIES summary: {passed}/{len(catalog['files'])} replies validated")
    return rows


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 74)
    print("Validation: synthetic .ONLV corpus (T01 parser)")
    print("=" * 74)
    onlv_rows = validate_onlv()
    print("\n".join(onlv_rows))

    print("\n" + "=" * 74)
    print("Validation: synthetic supplier replies (T05 schema + anchors + LV)")
    print("=" * 74)
    reply_rows = validate_replies()
    print("\n".join(reply_rows))

    fails = [r for r in onlv_rows + reply_rows if r.startswith("FAIL")]
    print("\n" + "-" * 74)
    if fails:
        print(f"RESULT: {len(fails)} FAILURES - corpus is NOT consistent; "
              "fix fixtures, never the parser.")
        for f in fails:
            print(" ", f)
        sys.exit(1)
    print("RESULT: ALL PASS - every fixture behaves as labeled.")


if __name__ == "__main__":
    main()
