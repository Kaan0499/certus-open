#!/usr/bin/env python3
"""Certus Postgres backup tool (B4 operations hygiene).

Dumps the database from ``CERTUS_DATABASE_URL`` to a custom-format
(``-Fc``) pg_dump file under ``backups/`` — Windows-safe (list argv, no
shell piping; the password travels via ``PGPASSWORD`` in the child env,
never the command line of a shell).

Usage (run from the repo root with the project venv's Python)::

    python scripts/backup_db.py                    # one dump, keep 14
    python scripts/backup_db.py --keep 30          # longer retention
    python scripts/backup_db.py --verify           # + pg_restore --list sanity check

Design notes
------------
* pg binaries are resolved the SAME way ``scripts/run_stack_native.py``
  does (portable ``.native/pgsql/bin`` — imported from that module, so
  the launcher and the backup never drift). ``CERTUS_PG_BIN`` overrides.
  Unlike the launcher, a backup NEVER downloads binaries: missing
  pg_dump is a hard, clearly-printed error.
* Connection details come from ``CERTUS_DATABASE_URL``
  (core.persistence.config; same default). Passwords never appear in
  argv — they are passed via the ``PGPASSWORD`` child env.
* ``--verify`` restore-lists the fresh dump via ``pg_restore --list``:
  a cheap proof the custom-format archive is readable, not a full
  restore (the full DR round-trip lives in ``scripts/backup_restore.py``).
* Retention: after a successful dump the oldest ``*_certus.dump`` files
  beyond ``--keep`` are deleted (timestamped names sort chronologically).
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import urllib.parse
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BACKUP_DIR = ROOT / "backups"
DUMP_SUFFIX = "_certus.dump"
DUMP_STAMP_FORMAT = "%Y-%m-%d_%H%M%S"
_DEFAULT_KEEP = 14

_DUMP_NAME_RE = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}" + re.escape(DUMP_SUFFIX) + r"$")


def _portable_pg_bin() -> Path:
    """The launcher's portable pg binary dir (single source of truth).

    Imported lazily from ``scripts.run_stack_native`` so ``--help`` (and the
    unit tests) work without that module's import side effects.
    """
    from scripts.run_stack_native import PG_BIN

    return PG_BIN


def log(msg: str) -> None:
    ts = datetime.now(tz=UTC).strftime("%H:%M:%S")
    print(f"[backup] {ts} {msg}", flush=True)


# --------------------------------------------------------------------------
# resolution (pg binaries + connection)
# --------------------------------------------------------------------------


def resolve_pg_tool(tool: str) -> str:
    """Locate ``pg_dump``/``pg_restore``: portable binaries first, then PATH.

    ``CERTUS_PG_BIN`` overrides the portable dir (same escape hatch as
    ``scripts/backup_restore.py``). Returning the bare name falls back to
    PATH so a system PostgreSQL install works too.
    """
    candidates = [_portable_pg_bin()]
    env_bin = os.environ.get("CERTUS_PG_BIN", "").strip()
    if env_bin:
        candidates.insert(0, Path(env_bin))
    for cand in candidates:
        if (cand / f"{tool}.exe").exists():
            return str(cand / f"{tool}.exe")
        if (cand / tool).exists():
            return str(cand / tool)
    return tool


def connection_from_url(url: str) -> dict:
    """Split a SQLAlchemy-style Postgres URL into pg client-tool parts.

    Accepts the ``postgresql(+psycopg)://user:pass@host:port/db`` forms the
    repo uses; the password is returned separately so it can be injected as
    ``PGPASSWORD`` instead of argv.
    """
    parts = urllib.parse.urlsplit(url)
    if parts.scheme and not parts.scheme.startswith("postgresql"):
        raise ValueError(f"not a postgres URL: {parts.scheme}://...")
    return {
        "host": parts.hostname or "localhost",
        "port": parts.port or 5432,
        "user": parts.username or "postgres",
        "password": urllib.parse.unquote(parts.password) if parts.password else None,
        "database": (parts.path or "").lstrip("/") or "certus",
    }


def _child_env(conn: dict) -> dict:
    env = dict(os.environ)
    if conn.get("password"):
        env["PGPASSWORD"] = conn["password"]
    return env


# --------------------------------------------------------------------------
# pure command construction (unit-tested without any pg binary)
# --------------------------------------------------------------------------


def build_dump_command(pg_dump: str, conn: dict, dest: Path) -> list[str]:
    """``pg_dump`` argv for a custom-format (-Fc) dump written via ``-f``.

    ``-f`` (instead of stdout piping) keeps the call Windows-safe: no shell,
    no pipe handles inherited by the child.
    """
    return [
        pg_dump,
        "-h",
        str(conn["host"]),
        "-p",
        str(conn["port"]),
        "-U",
        str(conn["user"]),
        "-d",
        str(conn["database"]),
        "-Fc",
        "-f",
        str(dest),
    ]


def build_verify_command(pg_restore: str, dump_path: Path) -> list[str]:
    """``pg_restore --list`` — sanity-check that the archive is readable."""
    return [pg_restore, "--list", str(dump_path)]


def select_stale(dumps: list[Path], keep: int) -> list[Path]:
    """The oldest dumps beyond ``keep`` (pure list logic — unit-tested)."""
    if keep < 1:
        raise ValueError("keep must be >= 1")
    ordered = sorted(dumps)
    return ordered[:-keep] if len(ordered) > keep else []


def prune_backups(backup_dir: Path, keep: int) -> list[Path]:
    """Delete the oldest ``*_certus.dump`` files beyond ``keep`` on disk."""
    dumps = sorted(backup_dir.glob(f"*{DUMP_SUFFIX}"))
    stale = select_stale(dumps, keep)
    for path in stale:
        path.unlink()
    return stale


def dump_name(now: datetime | None = None) -> str:
    """The timestamped dump filename: ``YYYY-MM-DD_HHMMSS_certus.dump``."""
    stamp = (now or datetime.now(tz=UTC)).strftime(DUMP_STAMP_FORMAT)
    return f"{stamp}{DUMP_SUFFIX}"


# --------------------------------------------------------------------------
# main flow
# --------------------------------------------------------------------------


def _database_url() -> str:
    url = os.environ.get("CERTUS_DATABASE_URL", "").strip()
    if url:
        return url
    from core.persistence.config import CERTUS_DATABASE_URL as _DEFAULT_URL

    return _DEFAULT_URL


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="pg_dump the Certus database to backups/ (custom format + retention)"
    )
    parser.add_argument(
        "--keep",
        type=int,
        default=_DEFAULT_KEEP,
        help="how many newest dumps to retain (default 14; older ones are deleted)",
    )
    parser.add_argument(
        "--verify",
        action="store_true",
        help="restore-list the fresh dump via pg_restore --list (sanity check)",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=BACKUP_DIR,
        help="target directory (default: <repo>/backups)",
    )
    args = parser.parse_args(argv)

    pg_dump = resolve_pg_tool("pg_dump")
    pg_restore = resolve_pg_tool("pg_restore")
    if not (Path(pg_dump).is_file() and Path(pg_restore).is_file()):
        log(f"ERROR: pg_dump/pg_restore not found (looked in {_portable_pg_bin()} and PATH).")
        log("Run 'python scripts/run_stack_native.py up' once to fetch the portable binaries,")
        log("or point CERTUS_PG_BIN at an existing PostgreSQL bin directory.")
        return 1

    try:
        conn = connection_from_url(_database_url())
    except ValueError as exc:
        log(f"ERROR: {exc}")
        return 1

    out_dir: Path = args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / dump_name()

    log(f"Dumping database {conn['database']!r} from {conn['host']}:{conn['port']} ...")
    dump_cmd = build_dump_command(pg_dump, conn, dest)
    try:
        r = subprocess.run(
            dump_cmd, capture_output=True, text=True, check=False, env=_child_env(conn)
        )
    except OSError as exc:
        log(f"ERROR: could not run {pg_dump}: {exc}")
        return 1
    if r.returncode != 0:
        log(f"ERROR: pg_dump failed (exit {r.returncode}): {r.stderr.strip()[-1500:]}")
        return 1
    size_kb = dest.stat().st_size // 1024 if dest.exists() else 0
    log(f"Wrote {dest} ({size_kb} KB)")

    if args.verify:
        log("Verifying archive readability (pg_restore --list) ...")
        verify_cmd = build_verify_command(pg_restore, dest)
        try:
            v = subprocess.run(
                verify_cmd, capture_output=True, text=True, check=False, env=_child_env(conn)
            )
        except OSError as exc:
            log(f"ERROR: could not run {pg_restore}: {exc}")
            return 1
        if v.returncode != 0:
            log(
                f"ERROR: dump failed verification (exit {v.returncode}): {v.stderr.strip()[-1500:]}"
            )
            log(f"Inspect/keep the file for post-mortem: {dest}")
            return 1
        tables = sum(1 for line in v.stdout.splitlines() if " TABLE " in line)
        log(f"Archive OK ({tables} table entries listed).")

    stale = prune_backups(out_dir, args.keep)
    for path in stale:
        log(f"Retention: deleted {path.name}")
    log(f"Done ({len(stale)} old dump(s) removed, keeping {args.keep}).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
