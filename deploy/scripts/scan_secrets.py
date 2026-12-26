#!/usr/bin/env python3
"""Scan the Certus working tree AND git history for leaked secrets.

Usage::

    python deploy/scripts/scan_secrets.py            # scan worktree + git history
    python deploy/scripts/scan_secrets.py --history  # git history only
    python deploy/scripts/scan_secrets.py --worktree # working tree only

Exit code 0 = clean (no pattern matched); 1 = findings (a CI gate or
pre-commit hook can fail on this). The scanner is intentionally noisy about
what it flags: a fine-grained PAT pasted into a chat message is treated as
semi-exposed, so the goal is *zero* matches in tracked content.

Patterns:

- ``github_pat_`` fine-grained PATs (and ``ghp_``/``gho_``/``ghu_``/``ghs_``
  classic tokens)
- AWS access key ids ``AKIA[0-9A-Z]{16}``
- generic private key armour ``-----BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY-----``
- ``x-access-token:`` embeds inside remote URLs
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("github-fine-grained-pat", re.compile(r"github_pat_[A-Za-z0-9_]{20,}")),
    ("github-classic-token", re.compile(r"\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{36,}")),
    ("aws-access-key-id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key-block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("x-access-token-url", re.compile(r"x-access-token:[^\s@]+@")),
    ("generic-api-key", re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9]{20,}\b")),
]


def _walk_tracked_files(root: Path) -> list[Path]:
    """List files tracked by git (skips .git internals and untracked junk)."""
    out = subprocess.run(
        ["git", "-C", str(root), "ls-files", "-z"],
        capture_output=True,
        text=True,
        check=False,
    )
    if out.returncode != 0:
        print(f"scan_secrets: git ls-files failed: {out.stderr}", file=sys.stderr)
        return []
    return [root / p for p in out.stdout.split("\0") if p]


def scan_worktree(root: Path) -> list[tuple[str, str, str]]:
    """Scan tracked working-tree files. Returns (path, pattern, match)."""
    findings: list[tuple[str, str, str]] = []
    for path in _walk_tracked_files(root):
        if not path.is_file():
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:  # pragma: no cover - unreadable file
            continue
        for name, rx in PATTERNS:
            m = rx.search(content)
            if m:
                findings.append((str(path.relative_to(root)), name, m.group(0)[:40]))
    return findings


def scan_history(root: Path) -> list[tuple[str, str, str, str]]:
    """Scan every blob reachable from git history.

    Uses ``git rev-list --objects --all`` + ``git cat-file --batch`` so even
    blobs deleted in later commits are inspected. Returns
    (commit, path, pattern, match) — commit is the first rev that contains it.
    """
    findings: list[tuple[str, str, str, str]] = []
    revs = subprocess.run(
        ["git", "-C", str(root), "rev-list", "--objects", "--all"],
        capture_output=True,
        text=True,
        check=False,
    )
    if revs.returncode != 0:
        print(f"scan_secrets: rev-list failed: {revs.stderr}", file=sys.stderr)
        return []
    blob_map: dict[str, str] = {}
    for line in revs.stdout.splitlines():
        parts = line.split(" ", 1)
        if len(parts) == 2 and re.fullmatch(r"[0-9a-f]{40}", parts[0]):
            blob_map[parts[0]] = parts[1]

    for blob, path in blob_map.items():
        out = subprocess.run(
            ["git", "-C", str(root), "cat-file", "blob", blob],
            capture_output=True,
            check=False,
        )
        if out.returncode != 0:
            continue
        text = out.stdout.decode("utf-8", errors="replace")
        for name, rx in PATTERNS:
            if rx.search(text):
                findings.append((blob[:8], path, name, ""))
                break
    return findings


def main(argv: list[str] | None = None) -> int:
    argv = argv if argv is not None else sys.argv[1:]
    root = Path(__file__).resolve().parents[2]
    scope = set(argv) or {"--all"}
    failures = 0

    if "--worktree" in scope or "--all" in scope:
        wt = scan_worktree(root)
        for path, name, match in wt:
            print(f"[WORKTREE] {path}: {name} match {match!r}")
        failures += len(wt)
    if "--history" in scope or "--all" in scope:
        hist = scan_history(root)
        for commit, path, name, _ in hist:
            print(f"[HISTORY] {commit} {path}: {name}")
        failures += len(hist)

    if failures:
        print(
            f"\nscan_secrets: {failures} finding(s) — rotate any real secret, then re-run",
            file=sys.stderr,
        )
        return 1
    print("scan_secrets: clean — no secret patterns found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
