#!/usr/bin/env python3
"""Export the live OpenAPI schema from the FastAPI app factory.

The exported document is committed at ``docs/openapi.json`` and CI fails if a
code change lets the live schema drift from the committed one — the API
contract stays reviewable in diffs, not discoverable in surprises.

Usage::

    python scripts/export_openapi.py            # write docs/openapi.json
    python scripts/export_openapi.py --check    # exit 1 if it would differ
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def build_schema() -> dict:
    """Build the app the same way production does and dump its OpenAPI JSON."""
    # Import late so --help works without the full dependency tree.
    import os
    import sys

    sys.path.insert(0, str(ROOT))
    os.environ.setdefault("CERTUS_DEV_NO_AUTH", "1")  # schema export never auths
    from app.api.main import create_app

    return create_app().openapi()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify only; exit 1 on drift")
    args = parser.parse_args()

    out_path = ROOT / "docs" / "openapi.json"
    current = json.loads(out_path.read_text(encoding="utf-8")) if out_path.exists() else None
    fresh = build_schema()

    if args.check:
        if current != fresh:
            print(f"DRIFT: {out_path} differs from the live schema.")
            print("Run: python scripts/export_openapi.py  (then commit the result)")
            return 1
        print(f"OK: {out_path} matches the live schema ({len(fresh.get('paths', {}))} paths).")
        return 0

    out_path.write_text(json.dumps(fresh, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"wrote {out_path} ({len(fresh.get('paths', {}))} paths)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
