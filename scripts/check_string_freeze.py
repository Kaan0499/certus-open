"""STRING-FREEZE gate (WS-5).

Compares the SHA256 of every locale file against
``app/web/src/i18n/locales/freeze_manifest.json``. A locale file changed
without an explicit manifest bump fails the gate - string changes must go
through a release-bump commit (update ``release`` + hashes in the manifest),
which CI enforces.

Usage:
    python scripts/check_string_freeze.py            # gate (exit 1 on drift)
    python scripts/check_string_freeze.py --bump     # refresh the manifest
                                                     # (deliberate release step)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOCALE_DIR = os.path.join(ROOT, "app", "web", "src", "i18n", "locales")
MANIFEST = os.path.join(LOCALE_DIR, "freeze_manifest.json")


def sha256_file(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def load_manifest() -> dict:
    with open(MANIFEST, encoding="utf-8") as fh:
        return json.load(fh)


def write_manifest(release: str) -> None:
    data = {"release": release, "files": {}}
    for name in sorted(os.listdir(LOCALE_DIR)):
        if name.endswith(".json") and name != "freeze_manifest.json":
            data["files"][name] = sha256_file(os.path.join(LOCALE_DIR, name))
    with open(MANIFEST, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, sort_keys=True)
        fh.write("\n")


def check() -> list[str]:
    problems: list[str] = []
    manifest = load_manifest()
    frozen = manifest.get("files", {})
    actual_names = {n for n in os.listdir(LOCALE_DIR) if n.endswith(".json")}
    for name, digest in frozen.items():
        path = os.path.join(LOCALE_DIR, name)
        if not os.path.exists(path):
            problems.append(f"missing_frozen_file:{name}")
            continue
        if sha256_file(path) != digest:
            problems.append(
                f"frozen_string_drift:{name} - bump the manifest "
                f"(scripts/check_string_freeze.py --bump) in the same "
                f"release as this change"
            )
    for name in sorted(actual_names - set(frozen)):
        if name != "freeze_manifest.json":
            problems.append(f"unfrozen_locale_file:{name}")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bump", metavar="RELEASE", help="refresh the manifest for a new release")
    args = parser.parse_args()
    if args.bump:
        write_manifest(args.bump)
        print(f"manifest bumped to release {args.bump}")
        return 0
    problems = check()
    for p in problems:
        print(p)
    print("OK" if not problems else f"FAILED ({len(problems)})", file=sys.stderr)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(main())
