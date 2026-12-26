"""B4 acceptance: scripts/backup_db.py (pg_dump custom-format backup tool).

The dump/verify subprocess calls are monkeypatched — no real Postgres or pg
binary is needed. Asserts:

    1. the pg_dump command uses custom format (``-Fc``) and the
       ``backups/YYYY-MM-DD_HHMMSS_certus.dump`` destination pattern
    2. retention deletion logic (``select_stale`` / ``prune_backups``) in
       isolation
    3. the end-to-end ``main()`` flow (monkeypatched subprocess): exit
       codes, command construction, retention deletion, --verify
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from scripts import backup_db
from scripts.backup_db import (
    DUMP_SUFFIX,
    build_dump_command,
    build_verify_command,
    connection_from_url,
    dump_name,
    prune_backups,
    select_stale,
)

FAKE_URL = "postgresql+psycopg://certus_rls:pw%40secret@127.0.0.1:5433/certus"


def _fake_run(monkeypatch, results: list[subprocess.CompletedProcess]):
    """Record subprocess.run argv; replay `results` in order (last one repeats)."""
    calls: list[list[str]] = []

    def fake_run(cmd, **_kwargs):
        calls.append([str(a) for a in cmd])
        return results[min(len(calls) - 1, len(results) - 1)]

    monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
    return calls


class TestConnectionParsing:
    def test_connection_from_url(self):
        conn = connection_from_url(FAKE_URL)
        assert conn["host"] == "127.0.0.1"
        assert conn["port"] == 5433
        assert conn["user"] == "certus_rls"
        assert conn["database"] == "certus"
        # percent-encoded password decoded, never embedded in the command
        assert conn["password"] == "pw@secret"

    def test_connection_defaults_for_minimal_url(self):
        conn = connection_from_url("postgresql://localhost")
        assert conn["port"] == 5432
        assert conn["user"] == "postgres"
        assert conn["database"] == "certus"
        assert conn["password"] is None

    def test_non_postgres_url_rejected(self):
        try:
            connection_from_url("mysql://x/y")
        except ValueError as exc:
            assert "not a postgres URL" in str(exc)
        else:
            raise AssertionError("mysql:// must be rejected")


class TestCommandConstruction:
    def test_dump_command_uses_custom_format(self):
        conn = connection_from_url(FAKE_URL)
        dest = Path("backups/2026-09-13_120000_certus.dump")
        cmd = build_dump_command("pg_dump.exe", conn, dest)
        assert "-Fc" in cmd, "custom format (-Fc) is the contract"
        assert cmd[cmd.index("-f") + 1] == str(dest), "dump written via -f (no shell piping)"
        assert cmd[cmd.index("-h") + 1] == "127.0.0.1"
        assert cmd[cmd.index("-p") + 1] == "5433"
        assert cmd[cmd.index("-U") + 1] == "certus_rls"
        assert cmd[cmd.index("-d") + 1] == "certus"
        # the password must never travel on the command line
        assert "pw@secret" not in cmd

    def test_verify_command_restores_list_only(self):
        cmd = build_verify_command("pg_restore.exe", Path("backups/x.dump"))
        assert cmd == ["pg_restore.exe", "--list", str(Path("backups/x.dump"))]

    def test_dump_name_pattern(self):
        name = dump_name()
        assert name.endswith(DUMP_SUFFIX)
        assert backup_db._DUMP_NAME_RE.match(name), f"{name} must match the documented pattern"


class TestRetention:
    def _seed_dumps(self, tmp_path: Path, count: int) -> list[Path]:
        paths = []
        for i in range(1, count + 1):
            p = tmp_path / f"2026-09-{i:02d}_000000{DUMP_SUFFIX}"
            p.write_bytes(b"PGDMP-fake")
            paths.append(p)
        return paths

    def test_select_stale_keeps_newest(self, tmp_path):
        paths = self._seed_dumps(tmp_path, 5)
        stale = select_stale(paths, keep=2)
        assert stale == paths[:3], "the three OLDEST dumps are selected for deletion"

    def test_select_stale_under_budget_selects_nothing(self, tmp_path):
        paths = self._seed_dumps(tmp_path, 3)
        assert select_stale(paths, keep=14) == []

    def test_prune_deletes_from_disk(self, tmp_path):
        paths = self._seed_dumps(tmp_path, 5)
        deleted = prune_backups(tmp_path, keep=2)
        assert [p.name for p in deleted] == [paths[0].name, paths[1].name, paths[2].name]
        remaining = sorted(p.name for p in tmp_path.glob(f"*{DUMP_SUFFIX}"))
        assert remaining == [paths[3].name, paths[4].name]

    def test_keep_must_be_positive(self, tmp_path):
        try:
            select_stale(self._seed_dumps(tmp_path, 3), keep=0)
        except ValueError:
            pass
        else:
            raise AssertionError("keep=0 must be rejected")


class TestMainFlow:
    def _patch_tools(self, tmp_path: Path, monkeypatch) -> None:
        """Fake pg_dump/pg_restore files (subprocess.run is faked too)."""
        for tool in ("pg_dump.exe", "pg_restore.exe"):
            (tmp_path / tool).write_bytes(b"")
        monkeypatch.setattr(
            backup_db, "resolve_pg_tool", lambda tool: str(tmp_path / f"{tool}.exe")
        )

    def test_successful_backup_builds_expected_command(self, tmp_path, monkeypatch, capsys):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        seen: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            seen.append([str(a) for a in cmd])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
        code = backup_db.main(["--out", str(tmp_path), "--keep", "2"])

        assert code == 0
        dump_cmd = seen[0]
        assert "-Fc" in dump_cmd
        dest = Path(dump_cmd[dump_cmd.index("-f") + 1])
        assert backup_db._DUMP_NAME_RE.match(dest.name), f"bad dump name {dest.name}"
        assert dest.parent == tmp_path
        assert "-d" in dump_cmd and dump_cmd[dump_cmd.index("-d") + 1] == "certus"
        out = capsys.readouterr().out
        assert "Wrote" in out

    def test_verify_runs_pg_restore_list(self, tmp_path, monkeypatch):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        seen: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            seen.append([str(a) for a in cmd])
            return subprocess.CompletedProcess(cmd, 0, stdout=" TABLE data ", stderr="")

        monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
        code = backup_db.main(["--out", str(tmp_path), "--verify"])
        assert code == 0
        assert len(seen) == 2
        assert "--list" in seen[1]

    def test_dump_failure_is_nonzero_exit(self, tmp_path, monkeypatch, capsys):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        monkeypatch.setattr(
            backup_db.subprocess,
            "run",
            lambda cmd, **_k: subprocess.CompletedProcess(cmd, 1, stdout="", stderr="boom"),
        )
        assert backup_db.main(["--out", str(tmp_path)]) == 1
        assert "pg_dump failed" in capsys.readouterr().out

    def test_verify_failure_is_nonzero_exit(self, tmp_path, monkeypatch, capsys):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        calls = {"n": 0}

        def fake_run(cmd, **_kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="corrupt archive")

        monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
        assert backup_db.main(["--out", str(tmp_path), "--verify"]) == 1
        assert "failed verification" in capsys.readouterr().out

    def test_retention_deletes_oldest_beyond_keep(self, tmp_path, monkeypatch):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        monkeypatch.setattr(
            backup_db.subprocess,
            "run",
            lambda cmd, **_k: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=""),
        )
        old = [tmp_path / f"2026-09-{i:02d}_000000{DUMP_SUFFIX}" for i in range(1, 4)]
        for p in old:
            p.write_bytes(b"PGDMP-fake")
        code = backup_db.main(["--out", str(tmp_path), "--keep", "1"])
        assert code == 0
        remaining = sorted(p.name for p in tmp_path.glob(f"*{DUMP_SUFFIX}"))
        # 3 pre-existing dumps (the fresh one is never written: subprocess is
        # faked), keep=1 -> the two OLDEST are deleted, the newest survives.
        assert remaining == [old[2].name]
        assert old[0].name not in remaining
        assert old[1].name not in remaining

    def test_env_url_wins_over_default(self, tmp_path, monkeypatch):
        self._patch_tools(tmp_path, monkeypatch)
        monkeypatch.setenv("CERTUS_DATABASE_URL", FAKE_URL)
        seen: list[list[str]] = []

        def fake_run(cmd, **_kwargs):
            seen.append([str(a) for a in cmd])
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        monkeypatch.setattr(backup_db.subprocess, "run", fake_run)
        assert backup_db.main(["--out", str(tmp_path)]) == 0
        dump_cmd = seen[0]
        assert dump_cmd[dump_cmd.index("-h") + 1] == "127.0.0.1"
        assert dump_cmd[dump_cmd.index("-U") + 1] == "certus_rls"
