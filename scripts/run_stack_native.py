"""Certus native (no-Docker) stack launcher.

Runs the full product stack WITHOUT Docker on Windows: portable PostgreSQL,
the FastAPI backend (uvicorn), the Vite/React frontend and the (stub) worker.

Commands (run from the repo root with the project venv's Python)::

    python scripts/run_stack_native.py up        # bring the whole stack up
    python scripts/run_stack_native.py status    # what is running
    python scripts/run_stack_native.py stop      # tear everything down cleanly
    python scripts/run_stack_native.py reset-db  # drop/recreate + re-migrate DB

Design notes
------------
* Postgres: portable EnterpriseDB binaries auto-downloaded (first run only) to
  ``.native/pgsql``, data dir ``.native/pgdata``, instance on 127.0.0.1:5433
  (the same local port production-like runs use). The app connects as
  the NON-OWNER ``certus_rls`` role so Postgres Row-Level Security is actually
  enforced (the runbook's production posture); the ``certus`` owner role owns
  the DB and runs migrations.
* Redis: NOT required. ``app/worker.py`` is a stub (prints + exits); the
  pipeline runs synchronously in the API process. The launcher runs the stub
  for parity with docker-compose.yml but nothing depends on Redis.
* LLM: the repo's ``.env`` ships a placeholder API key, so ``up`` starts the
  backend in OFFLINE mode by default: it injects the same deterministic
  "recorded" ``model_call`` that ``scripts/dev_backend_deterministic.py`` uses
  (prices are derived from the supplier reply text pasted into the pipeline,
  citations resolve against that text). Set a REAL ``CERTUS_LLM_API_KEY`` in
  ``.env`` (or the environment) and the launcher automatically switches to the
  live gateway. Pass ``--model live`` / ``--model offline`` to force either.
* State: process PIDs + secrets live under ``.native/`` (gitignored).
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
import urllib.request
import zipfile
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NATIVE = ROOT / ".native"
PG_BIN = NATIVE / "pgsql" / "bin"
PGDATA = NATIVE / "pgdata"
LOG_DIR = NATIVE / "logs"
STACK_FILE = NATIVE / "stack.json"
JWT_FILE = NATIVE / "jwt_secret.txt"
PG_LOG = NATIVE / "pg.log"

PG_PORT = int(os.environ.get("CERTUS_PG_PORT", "5433"))
API_PORT = int(os.environ.get("CERTUS_API_PORT", "8000"))
WEB_PORT = int(os.environ.get("CERTUS_WEB_PORT", "5173"))

DB_NAME = "certus"
DB_OWNER = os.environ.get("CERTUS_DB_USER", "certus")
RLS_USER = "certus_rls"
RLS_PASS = "certus_rls"
SUPERUSER = "postgres"

#: Postgres the app itself connects as — the NON-OWNER RLS role (runbook §3).
PG_URL = f"postgresql+psycopg://{RLS_USER}:{RLS_PASS}@127.0.0.1:{PG_PORT}/{DB_NAME}"

#: The repo's .env ships this placeholder; treat it as "no live key".
PLACEHOLDER_LLM_KEYS = {"", "sk-your-opencode-zen-key"}

PG_ZIP_URL = "https://get.enterprisedb.com/postgresql/postgresql-16.6-1-windows-x64-binaries.zip"

_WIN = os.name == "nt"
_CREATE_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


def log(msg: str) -> None:
    ts = datetime.now(UTC).strftime("%H:%M:%S")
    print(f"[native] {ts} {msg}", flush=True)


# --------------------------------------------------------------------------
# .env handling
# --------------------------------------------------------------------------


def load_env_file() -> dict:
    """Parse the repo root .env (KEY=VALUE, comments/blank ignored)."""
    env: dict = {}
    path = ROOT / ".env"
    if not path.exists():
        return env
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip().strip('"').strip("'")
    return env


def llm_api_key() -> str:
    """The effective CERTUS_LLM_API_KEY from env or .env (may be placeholder)."""
    return (
        os.environ.get("CERTUS_LLM_API_KEY") or load_env_file().get("CERTUS_LLM_API_KEY") or ""
    ).strip()


def has_real_llm_key() -> bool:
    key = llm_api_key()
    return key not in PLACEHOLDER_LLM_KEYS


# --------------------------------------------------------------------------
# Postgres lifecycle
# --------------------------------------------------------------------------


def _psql(
    args: list[str], *, db: str = "postgres", user: str = SUPERUSER
) -> subprocess.CompletedProcess:
    cmd = [
        str(PG_BIN / "psql.exe"),
        "-h",
        "127.0.0.1",
        "-p",
        str(PG_PORT),
        "-U",
        user,
        "-d",
        db,
        "-tA",
        "-X",
        "-q",
        *args,
    ]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, check=False)


def pg_is_running() -> bool:
    cmd = [str(PG_BIN / "pg_isready.exe"), "-h", "127.0.0.1", "-p", str(PG_PORT)]
    try:
        return subprocess.run(cmd, capture_output=True, timeout=15, check=False).returncode == 0
    except Exception:
        return False


def ensure_pg_binaries(no_download: bool) -> None:
    """Make sure the portable Postgres binaries exist (download once)."""
    if (PG_BIN / "postgres.exe").exists():
        return
    if no_download:
        log(f"ERROR: Postgres binaries missing at {PG_BIN} and --no-download was passed.")
        sys.exit(1)
    NATIVE.mkdir(parents=True, exist_ok=True)
    zip_path = NATIVE / PG_ZIP_URL.rsplit("/", 1)[-1]
    log(f"Downloading portable PostgreSQL 16 ({PG_ZIP_URL}) — ~300 MB, first run only ...")
    tmp = zip_path.with_suffix(".zip.part")
    with urllib.request.urlopen(PG_ZIP_URL, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length", "0") or 0)
        done = 0
        with tmp.open("wb") as out:
            while True:
                chunk = resp.read(1 << 20)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total:
                    pct = int(100 * done / total)
                    print(
                        f"\r  {pct:3d}% ({done // (1 << 20)} MiB / {total // (1 << 20)} MiB)",
                        end="",
                        flush=True,
                    )
    print()
    tmp.replace(zip_path)
    log(f"Extracting to {NATIVE / 'pgsql'} ...")
    with zipfile.ZipFile(zip_path) as zf:
        zf.extractall(NATIVE)
    zip_path.unlink(missing_ok=True)
    if not (PG_BIN / "postgres.exe").exists():
        log("ERROR: extraction did not produce .native/pgsql/bin/postgres.exe")
        sys.exit(1)
    log("Postgres binaries ready.")


def ensure_pgdata() -> None:
    if (PGDATA / "PG_VERSION").exists():
        return
    log("Initializing Postgres data directory (initdb) ...")
    PGDATA.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        [
            str(PG_BIN / "initdb.exe"),
            "-D",
            str(PGDATA),
            "-U",
            SUPERUSER,
            "-E",
            "UTF8",
            "-A",
            "trust",
            "--no-locale",
        ],
        capture_output=True,
        text=True,
        timeout=180,
        check=True,
    )
    if r.returncode != 0:
        log(f"initdb failed: {r.stderr[-1500:]}")
        sys.exit(1)


def start_pg() -> None:
    if pg_is_running():
        log(f"Postgres already running on 127.0.0.1:{PG_PORT}.")
        return
    log(f"Starting Postgres on 127.0.0.1:{PG_PORT} ...")
    # NOTE: never capture pg_ctl's stdout/stderr via pipes — the daemonized
    # postmaster inherits the pipe handles so EOF never arrives and the call
    # hangs. pg_ctl already writes its status into ``-l pg.log``.
    r = subprocess.run(
        [
            str(PG_BIN / "pg_ctl.exe"),
            "-D",
            str(PGDATA),
            "-l",
            str(PG_LOG),
            "-o",
            f"-p {PG_PORT}",
            "start",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )
    if r.returncode != 0:
        log(f"pg_ctl start failed (exit {r.returncode}). See {PG_LOG}")
        sys.exit(1)
    for _ in range(30):
        if pg_is_running():
            log("Postgres is up.")
            return
        time.sleep(1)
    log(f"Postgres did not become ready. See {PG_LOG}")
    sys.exit(1)


def ensure_role_and_db() -> None:
    """Create the owner role + databases (idempotent, cluster-global)."""
    exists = _psql(["-c", f"SELECT 1 FROM pg_roles WHERE rolname='{DB_OWNER}'"]).stdout.strip()
    if exists != "1":
        log(f"Creating role {DB_OWNER!r} ...")
        _psql(["-c", f"CREATE ROLE {DB_OWNER} LOGIN PASSWORD '{DB_OWNER}'"])
    for db in (DB_NAME, f"{DB_NAME}_test"):
        exists = _psql(["-c", f"SELECT 1 FROM pg_database WHERE datname='{db}'"]).stdout.strip()
        if exists != "1":
            log(f"Creating database {db!r} (owner {DB_OWNER}) ...")
            _psql(["-c", f"CREATE DATABASE {db} OWNER {DB_OWNER}"])


def ensure_rls_role() -> None:
    """Non-owner app role so Postgres RLS is enforced (runbook §3 bootstrap)."""
    exists = _psql(["-c", f"SELECT 1 FROM pg_roles WHERE rolname='{RLS_USER}'"]).stdout.strip()
    if exists != "1":
        log(f"Creating RLS (non-owner) role {RLS_USER!r} ...")
        _psql(["-c", f"CREATE ROLE {RLS_USER} LOGIN PASSWORD '{RLS_PASS}'"])
    # Grants are per-database; apply to the certus DB.  ALTER DEFAULT PRIVILEGES
    # for the table owner (certus) makes future migrated tables inherit grants.
    statements = [
        f"GRANT USAGE ON SCHEMA public TO {RLS_USER}",
        f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {RLS_USER}",
        (
            f"ALTER DEFAULT PRIVILEGES FOR ROLE {DB_OWNER} IN SCHEMA public "
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {RLS_USER}"
        ),
        f"GRANT ALL ON ALL SEQUENCES IN SCHEMA public TO {RLS_USER}",
    ]
    for stmt in statements:
        r = _psql(["-c", stmt], db=DB_NAME)
        if r.returncode != 0 and "already exists" not in r.stderr:
            log(f"grant warning ({stmt[:40]}...): {r.stderr.strip()[:200]}")
    log("RLS role + grants ready.")


def run_migrations() -> None:
    """Apply alembic head (idempotent; runs as the owner role)."""
    # Migrations run as the DB owner (``certus``); the APP connects as the
    # non-owner ``certus_rls`` role so RLS is enforced at runtime.
    owner_url = f"postgresql+psycopg://{DB_OWNER}@127.0.0.1:{PG_PORT}/{DB_NAME}"
    log("Running alembic upgrade head ...")
    try:
        from core.persistence.migrations import run_migrations as _run

        _run(owner_url)
    except Exception as exc:  # broad by design: operator-facing boot script
        log(f"Migration failed: {exc}")
        sys.exit(1)
    log("Migrations up to date.")


def stop_pg() -> None:
    if not pg_is_running():
        log("Postgres already stopped.")
        return
    log("Stopping Postgres ...")
    r = subprocess.run(
        [str(PG_BIN / "pg_ctl.exe"), "-D", str(PGDATA), "-m", "fast", "stop"],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=60,
        check=False,
    )
    if r.returncode != 0:
        log(f"pg_ctl stop exited {r.returncode} (postmaster may already be gone).")
    for _ in range(20):
        if not pg_is_running():
            log("Postgres stopped.")
            return
        time.sleep(1)
    log("WARNING: Postgres still responding; continuing.")


# --------------------------------------------------------------------------
# JWT secret
# --------------------------------------------------------------------------


def resolve_jwt_secret() -> str:
    env_secret = os.environ.get("CERTUS_JWT_SECRET", "").strip()
    if env_secret:
        return env_secret
    if JWT_FILE.exists():
        secret = JWT_FILE.read_text(encoding="utf-8").strip()
        if len(secret.encode("utf-8")) >= 32:
            return secret
    secret = secrets.token_urlsafe(32)
    JWT_FILE.write_text(secret, encoding="utf-8")
    log(f"Generated CERTUS_JWT_SECRET -> {JWT_FILE}")
    return secret


# --------------------------------------------------------------------------
# Offline (deterministic) model_call — shared module app/api/offline_model.py
# --------------------------------------------------------------------------

from app.api.offline_model import (  # noqa: E402  (sys.path set below)
    make_deterministic_model_call,
)

# --------------------------------------------------------------------------
# Process management
# --------------------------------------------------------------------------


def _base_env() -> dict:
    env = dict(os.environ)
    env.pop("CERTUS_DATABASE_URL", None)  # we set it explicitly below
    # Real environment wins over .env (so a live CERTUS_LLM_API_KEY exported in
    # the shell is not clobbered by the repo's placeholder).
    for key, value in load_env_file().items():
        env.setdefault(key, value)
    env["CERTUS_DATABASE_URL"] = PG_URL
    env["CERTUS_REQUIRE_AUTH"] = "1"
    env["CERTUS_ROOT"] = str(ROOT)
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONUNBUFFERED"] = "1"
    return env


def _spawn_detached(
    argv: list[str], log_name: str, cwd: Path = ROOT, extra_env: dict | None = None
) -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_file = (LOG_DIR / log_name).open("ab", buffering=0)
    env = _base_env()
    if extra_env:
        env.update(extra_env)
    flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS if _WIN else 0
    proc = subprocess.Popen(
        argv,
        cwd=str(cwd),
        env=env,
        stdout=log_file,
        stderr=log_file,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
    )
    return proc.pid


def _kill_pid_tree(pid: int) -> None:
    if not pid:
        return
    if _WIN:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=30,
            check=False,
        )
    else:
        subprocess.run(["kill", "-9", str(pid)], capture_output=True, timeout=15, check=False)


def _http_ok(port: int, path: str = "/", timeout: float = 3.0) -> bool:
    # Vite binds to "localhost" which may be IPv6-only ([::1]) on Windows;
    # probe both families.
    for host in ("127.0.0.1", "[::1]"):
        try:
            with urllib.request.urlopen(f"http://{host}:{port}{path}", timeout=timeout) as r:
                if r.status == 200:
                    return True
        except Exception:
            continue
    return False


def _read_stack() -> dict:
    if STACK_FILE.exists():
        try:
            return json.loads(STACK_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _write_stack(stack: dict) -> None:
    STACK_FILE.write_text(json.dumps(stack, indent=2), encoding="utf-8")


# --------------------------------------------------------------------------
# subcommands
# --------------------------------------------------------------------------


def cmd_serve_backend(args: argparse.Namespace) -> None:
    """Entrypoint for the detached backend process (internal)."""
    model = args.model
    demo_mode = getattr(args, "demo", False)
    if demo_mode:
        os.environ["CERTUS_DEMO_MODE"] = "1"
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    import uvicorn

    from app.api.main import create_app
    from core.persistence.config import session_factory as _db_session_factory

    # The consolidated deps layer reads request-scoped SYNC sessions from
    # app.state.session_factory and the auth store uses a sync factory too;
    # both bind to this stack's database URL (non-owner certus_rls role).
    _url = os.environ["CERTUS_DATABASE_URL"]

    if model == "offline":
        model_call = make_deterministic_model_call()
        log("Backend mode: OFFLINE (deterministic model_call injected).")
    elif model == "live":
        model_call = None
        log("Backend mode: LIVE (env-configured LLM gateway).")
    else:  # auto
        model_call = None if has_real_llm_key() else make_deterministic_model_call()
        log(
            "Backend mode: LIVE"
            if model_call is None
            else "Backend mode: OFFLINE (no real CERTUS_LLM_API_KEY)"
        )

    app = create_app(
        model_call=model_call,
        session_factory=_db_session_factory(_url),
        auth_session_factory=_db_session_factory(_url),
        jwt_secret=os.environ.get("CERTUS_JWT_SECRET"),
        require_auth=True,
        dataset_root=ROOT / "data" / "datasets",
        demo_mode=demo_mode,
    )
    # F27 (security-testing 2026-09-20): no Server: uvicorn disclosure header.
    # F31 (security-testing 2026-09-20, adversarial re-verification): uvicorn's
    # default proxy_headers=True rewrites request.client from X-Forwarded-For
    # for any peer in forwarded_allow_ips (default 127.0.0.1,::1) BEFORE the
    # app runs - which silently defeats the app-side trusted-proxy rate-limit
    # logic (F18: CERTUS_TRUST_FORWARDED_FOR + CERTUS_TRUSTED_PROXY_IPS).
    # Disable the framework rewrite so app-side XFF handling is the single
    # trusted source of truth (operator opts in explicitly when behind a LB).
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=API_PORT,
        log_level="info",
        server_header=False,
        proxy_headers=False,
    )


def cmd_up(args: argparse.Namespace) -> None:
    log(f"Certus native stack — repo root {ROOT}")
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Postgres
    ensure_pg_binaries(args.no_download)
    ensure_pgdata()
    start_pg()
    ensure_role_and_db()
    ensure_rls_role()
    run_migrations()

    # 2. secrets
    jwt_secret = resolve_jwt_secret()

    # 3. decide LLM mode
    model = args.model or ("live" if has_real_llm_key() else "offline")

    stack = _read_stack()

    # 4. backend
    if _http_ok(API_PORT, "/metrics"):
        log(f"Backend already serving on 127.0.0.1:{API_PORT} — skipping.")
    else:
        extra = {"CERTUS_JWT_SECRET": jwt_secret, "CERTUS_DATABASE_URL": PG_URL}
        cmd = [sys.executable, str(Path(__file__).resolve()), "serve-backend", "--model", model]
        if getattr(args, "demo", False):
            cmd.append("--demo")
            extra["CERTUS_DEMO_MODE"] = "1"
        pid = _spawn_detached(
            cmd,
            "backend.log",
            cwd=ROOT,
            extra_env=extra,
        )
        stack["backend_pid"] = pid
        _write_stack(stack)
        mode = "demo" if getattr(args, "demo", False) else model
        log(f"Backend starting (pid {pid}, auth enabled, model={mode}) ...")
        for _ in range(90):
            if _http_ok(API_PORT, "/metrics"):
                log(f"Backend up: http://127.0.0.1:{API_PORT} (docs /docs)")
                break
            time.sleep(1)
        else:
            log(f"Backend did not become ready — see {LOG_DIR / 'backend.log'}")
            sys.exit(1)

    # 5. frontend
    web_dir = ROOT / "app" / "web"
    if not (web_dir / "node_modules").exists():
        log("Frontend node_modules missing — running npm install (first run) ...")
        subprocess.run(["npm.cmd", "install"], cwd=str(web_dir), timeout=600, check=True)
    if _http_ok(WEB_PORT):
        log(f"Frontend already serving on 127.0.0.1:{WEB_PORT} — skipping.")
    else:
        # Invoke vite through node directly: spawning npm.cmd detached is
        # unreliable on Windows (the cmd wrapper can hang without a console).
        vite_js = web_dir / "node_modules" / "vite" / "bin" / "vite.js"
        pid = _spawn_detached(
            ["node", str(vite_js), "--port", str(WEB_PORT), "--strictPort"],
            "frontend.log",
            cwd=web_dir,
        )
        stack["frontend_pid"] = pid
        _write_stack(stack)
        log(f"Frontend (vite) starting (pid {pid}) ...")
        for _ in range(90):
            if _http_ok(WEB_PORT):
                log(f"Frontend up: http://127.0.0.1:{WEB_PORT}")
                break
            time.sleep(1)
        else:
            log(f"Frontend did not become ready — see {LOG_DIR / 'frontend.log'}")

    # 6. worker (stub — runs once, exits; Redis NOT required)
    worker_pid = _spawn_detached(
        [sys.executable, "-m", "app.worker"],
        "worker.log",
        cwd=ROOT,
    )
    stack["worker_pid"] = worker_pid
    log("Worker (stub) started — no Redis required for the E2E path.")

    stack.update(
        {
            "started": datetime.now(UTC).isoformat(),
            "jwt_secret": jwt_secret,
            "model": model,
            "demo": bool(getattr(args, "demo", False)),
            "pg_port": PG_PORT,
            "api_port": API_PORT,
            "web_port": WEB_PORT,
        }
    )
    _write_stack(stack)
    log("Stack is UP. Stop with: python scripts/run_stack_native.py stop")
    log(f"  Postgres :127{PG_PORT}  Backend :{API_PORT}  Frontend :{WEB_PORT}")


def cmd_status(_args: argparse.Namespace) -> None:
    stack = _read_stack()
    print(f"Postgres :{PG_PORT}  ->  {'RUNNING' if pg_is_running() else 'stopped'}")
    print(f"Backend  :{API_PORT}  ->  {'UP' if _http_ok(API_PORT, '/metrics') else 'down'}")
    print(f"Frontend :{WEB_PORT}  ->  {'UP' if _http_ok(WEB_PORT) else 'down'}")
    if stack.get("backend_pid"):
        print(
            f"backend pid {stack['backend_pid']}, frontend pid {stack.get('frontend_pid')}, "
            f"worker pid {stack.get('worker_pid')}, model={stack.get('model')}"
        )
    if not stack and not pg_is_running():
        print("No stack state found (nothing started by this launcher).")


def cmd_stop(_args: argparse.Namespace) -> None:
    stack = _read_stack()
    for name in ("backend_pid", "frontend_pid", "worker_pid"):
        pid = stack.get(name)
        if pid:
            log(f"Stopping {name} (pid {pid}) ...")
            _kill_pid_tree(pid)
    stop_pg()
    if STACK_FILE.exists():
        STACK_FILE.unlink()
    log("Stack stopped.")


def cmd_reset_db(_args: argparse.Namespace) -> None:
    """Stop the backend, drop + recreate the certus DB, re-migrate, restart backend."""
    stack = _read_stack()
    if stack.get("backend_pid"):
        log("Stopping backend (DB reset requires it) ...")
        _kill_pid_tree(stack["backend_pid"])
        stack.pop("backend_pid", None)
        _write_stack(stack)
    if not pg_is_running():
        ensure_pgdata()
        start_pg()
    ensure_role_and_db()
    log(f"Dropping and recreating database {DB_NAME!r} ...")
    _psql(
        [
            "-c",
            (
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname=current_database() AND pid<>pg_backend_pid()"
            ),
        ],
        db=DB_NAME,
    )
    _psql(["-c", f"DROP DATABASE IF EXISTS {DB_NAME}"])
    _psql(["-c", f"CREATE DATABASE {DB_NAME} OWNER {DB_OWNER}"])
    ensure_rls_role()
    run_migrations()
    jwt_secret = resolve_jwt_secret()
    extra = {"CERTUS_JWT_SECRET": jwt_secret, "CERTUS_DATABASE_URL": PG_URL}
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "serve-backend",
        "--model",
        stack.get("model", "offline"),
    ]
    if stack.get("demo", False):
        cmd.append("--demo")
        extra["CERTUS_DEMO_MODE"] = "1"
    pid = _spawn_detached(
        cmd,
        "backend.log",
        cwd=ROOT,
        extra_env=extra,
    )
    stack["backend_pid"] = pid
    stack["jwt_secret"] = jwt_secret
    _write_stack(stack)
    log(f"Database reset + migrated; backend restarted (pid {pid}).")


def main() -> None:
    # Make ``core.*`` / ``app.*`` importable no matter where the script is invoked from.
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))

    parser = argparse.ArgumentParser(description="Certus native (no-Docker) stack launcher")
    sub = parser.add_subparsers(dest="command", required=True)

    p_up = sub.add_parser("up", help="bring the whole stack up")
    p_up.add_argument(
        "--no-download", action="store_true", help="fail instead of downloading Postgres binaries"
    )
    p_up.add_argument("--model", choices=["live", "offline"], help="force LLM mode (default: auto)")
    p_up.add_argument(
        "--demo",
        action="store_true",
        help="run in DEMO mode (CERTUS_DEMO_MODE=1): offline LLM, billing/OAuth/outreach gated, "
        "exports marked DEMO — ideal for customer self-serve demos",
    )
    p_up.set_defaults(fn=cmd_up)

    p_serve = sub.add_parser("serve-backend", help="(internal) run the backend process")
    p_serve.add_argument("--model", default="auto", choices=["live", "offline", "auto"])
    p_serve.add_argument(
        "--demo", action="store_true", help="run the backend in demo mode (CERTUS_DEMO_MODE=1)"
    )
    p_serve.set_defaults(fn=cmd_serve_backend)

    p_status = sub.add_parser("status", help="show what is running")
    p_status.set_defaults(fn=cmd_status)

    p_stop = sub.add_parser("stop", help="tear the stack down cleanly")
    p_stop.set_defaults(fn=cmd_stop)

    p_reset = sub.add_parser("reset-db", help="drop/recreate + re-migrate the DB, restart backend")
    p_reset.set_defaults(fn=cmd_reset_db)

    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
