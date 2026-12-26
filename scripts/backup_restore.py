#!/usr/bin/env python
"""Backup / restore / DR-verify for the Certus Postgres instance.

Usage (from repo root, project venv):
    python scripts/backup_restore.py backup [--out DIR]     # pg_dump -> gzip
    python scripts/backup_restore.py restore <dump.sql.gz>  # drop/recreate + load
    python scripts/backup_restore.py verify <dump.sql.gz>   # round-trip into a
                                               scratch DB and diff table counts

The dump targets the local portable instance by default; override with:
    CERTUS_PGHOST / CERTUS_PGPORT / CERTUS_PGUSER / CERTUS_PGDATABASE

`verify` is the DR test: it proves a backup actually restores to a database
whose row counts match the source, without touching the live databases.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import os
import subprocess
import sys
from datetime import UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = ROOT / "backups"

PG_BIN_CANDIDATES = [
    ROOT / ".native" / "pgsql" / "bin",
    Path(os.environ.get("CERTUS_PG_BIN", "")) if os.environ.get("CERTUS_PG_BIN") else None,
]

DEFAULTS = {
    "host": os.environ.get("CERTUS_PGHOST", "localhost"),
    "port": os.environ.get("CERTUS_PGPORT", "5433"),
    "user": os.environ.get("CERTUS_PGUSER", "certus"),
    "database": os.environ.get("CERTUS_PGDATABASE", "certus"),
}


def _pg(tool: str) -> str:
    for cand in PG_BIN_CANDIDATES:
        if cand and (cand / f"{tool}.exe").exists():
            return str(cand / f"{tool}.exe")
        if cand and (cand / tool).exists():
            return str(cand / tool)
    return tool


def _conn_args(database: str | None = None) -> list[str]:
    db = database or DEFAULTS["database"]
    return ["-h", DEFAULTS["host"], "-p", DEFAULTS["port"], "-U", DEFAULTS["user"], "-d", db]


def backup(out_dir: Path | None = None) -> Path:
    BACKUP_DIR.mkdir(exist_ok=True)
    target_dir = out_dir or BACKUP_DIR
    stamp = _dt.datetime.now(tz=UTC).strftime("%Y%m%d-%H%M%S")
    dump_path = target_dir / f"{DEFAULTS['database']}-{stamp}.sql.gz"
    dump = subprocess.run(
        [_pg("pg_dump"), *_conn_args(), "--no-owner"],
        capture_output=True,
        check=True,
    )
    import gzip

    with gzip.open(dump_path, "wb") as fh:
        fh.write(dump.stdout)
    size_kb = dump_path.stat().st_size // 1024
    print(f"[backup] {dump_path} ({size_kb} KB)")
    return dump_path


def _table_counts(db: str) -> dict[str, int]:
    sql = (
        "SELECT relname, n_live_tup FROM pg_stat_user_tables "
        "WHERE schemaname='public' ORDER BY relname;"
    )
    out = subprocess.run(
        [_pg("psql"), *_conn_args(db), "-t", "-A", "-F", "|", "-c", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    counts = {}
    for line in out.stdout.splitlines():
        if "|" in line:
            name, n = line.split("|", 1)
            counts[name] = int(n or 0)
    return counts


def restore(dump_file: Path) -> None:
    print(f"[restore] dropping + recreating {DEFAULTS['database']!r}")

    def _admin(sql: str) -> None:
        subprocess.run(
            [
                _pg("psql"),
                "-h",
                DEFAULTS["host"],
                "-p",
                DEFAULTS["port"],
                "-U",
                DEFAULTS["user"],
                "-d",
                "postgres",
                "-c",
                sql,
            ],
            capture_output=True,
            text=True,
            check=True,
        )

    _admin(f"DROP DATABASE IF EXISTS {DEFAULTS['database']};")
    _admin(f"CREATE DATABASE {DEFAULTS['database']};")
    import gzip

    with gzip.open(dump_file, "rb") as fh:
        payload = fh.read()
    subprocess.run(
        [_pg("psql"), *_conn_args()],
        input=payload,
        capture_output=True,
        check=True,
    )
    print(f"[restore] done from {dump_file}")


def verify_roundtrip(dump_file: Path) -> None:
    """Restore into scratch DB `certus_dr_verify` and diff row counts."""
    scratch = "certus_dr_verify"

    def _admin2(sql: str) -> None:
        subprocess.run(
            [
                _pg("psql"),
                "-h",
                DEFAULTS["host"],
                "-p",
                DEFAULTS["port"],
                "-U",
                DEFAULTS["user"],
                "-d",
                "postgres",
                "-c",
                sql,
            ],
            capture_output=True,
            text=True,
            check=True,
        )

    _admin2(f"DROP DATABASE IF EXISTS {scratch};")
    _admin2(f"CREATE DATABASE {scratch};")
    import gzip

    with gzip.open(dump_file, "rb") as fh:
        payload = fh.read()
    subprocess.run(
        [_pg("psql"), *_conn_args(scratch)],
        input=payload,
        capture_output=True,
        check=True,
    )
    src = _table_counts(DEFAULTS["database"])
    dst = _table_counts(scratch)
    problems = []
    for table, n in src.items():
        if dst.get(table) != n:
            problems.append(f"{table}: src={n} restored={dst.get(table)}")
    missing = set(dst) - set(src)
    # clean up scratch
    subprocess.run(
        [
            _pg("psql"),
            "-h",
            DEFAULTS["host"],
            "-p",
            DEFAULTS["port"],
            "-U",
            DEFAULTS["user"],
            "-d",
            "postgres",
            "-c",
            f"DROP DATABASE IF EXISTS {scratch};",
        ],
        capture_output=True,
        text=True,
        check=False,  # scratch cleanup is best-effort
    )
    if problems:
        print("[verify] FAIL — count mismatches:")
        for p in problems:
            print("   ", p)
        sys.exit(1)
    print(
        f"[verify] PASS — {len(src)} tables match "
        f"(sum={sum(src.values())} rows){'; extra tables ignored: ' + ','.join(sorted(missing)) if missing else ''}"
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("--out", default=None)
    r = sub.add_parser("restore")
    r.add_argument("dump")
    v = sub.add_parser("verify")
    v.add_argument("dump")
    args = ap.parse_args()
    if args.cmd == "backup":
        backup(Path(args.out) if args.out else None)
    elif args.cmd == "restore":
        restore(Path(args.dump))
    else:
        verify_roundtrip(Path(args.dump))
