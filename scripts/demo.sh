#!/usr/bin/env bash
# Start the Certus demo with one command: ./scripts/demo.sh
#
# Installs what is missing into this folder, creates a local database with
# made-up data, and starts the app. Press Ctrl+C to stop everything.
set -euo pipefail
cd "$(dirname "$0")/.."

DB="${CERTUS_DEMO_DB:-certus_open_demo}"
API_PORT="${CERTUS_API_PORT:-8000}"
WEB_PORT="${CERTUS_WEB_PORT:-5173}"
LOGS=.native/logs

fail() { printf '\n%s\n' "$1" >&2; exit 1; }
port_busy() { (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

PYTHON=""
for candidate in python3.13 python3.12 python3; do
  if command -v "$candidate" >/dev/null && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
    PYTHON="$candidate"
    break
  fi
done
[ -n "$PYTHON" ] || fail "Python 3.12 or newer is missing. Get it at https://www.python.org/downloads/"
command -v node >/dev/null && [ "$(node -p 'process.versions.node.split(".")[0]')" -ge 22 ] ||
  fail "Node.js 22 or newer is missing. Get it at https://nodejs.org/"
command -v psql >/dev/null || fail "PostgreSQL is missing. On a Mac: brew install postgresql@16 && brew services start postgresql@16"
psql -d postgres -Atc 'select 1' >/dev/null 2>&1 ||
  fail "PostgreSQL is installed, but I cannot connect to it. Is it running, and does your user have a database role?"
for port in "$API_PORT" "$WEB_PORT"; do
  if port_busy "$port"; then
    fail "Port $port is in use. Pick others, for example: CERTUS_API_PORT=8010 CERTUS_WEB_PORT=5180 ./scripts/demo.sh"
  fi
done

mkdir -p "$LOGS"
if [ ! -x .venv/bin/uvicorn ]; then
  echo "Installing the Python parts (first run only) ..."
  [ -d .venv ] || "$PYTHON" -m venv .venv
  .venv/bin/pip install --quiet --disable-pip-version-check -e . "uvicorn[standard]>=0.29" ||
    fail "pip could not install the Python parts. The reason is shown above."
fi
if [ ! -d app/web/node_modules ]; then
  echo "Installing the web parts (first run only) ..."
  (cd app/web && npm ci --no-audit --no-fund --loglevel=error) ||
    fail "npm could not install the web parts. The reason is shown above."
fi

psql -d postgres -Atc "select 1 from pg_database where datname = '$DB'" | grep -q 1 || createdb "$DB"

export CERTUS_DATABASE_URL="postgresql+psycopg://localhost/$DB"
export CERTUS_DEMO_MODE=1
CERTUS_JWT_SECRET="$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')"
export CERTUS_JWT_SECRET
export CERTUS_API_URL="http://127.0.0.1:$API_PORT"
export CERTUS_CSRF_ALLOWED_ORIGINS="http://localhost:$WEB_PORT,http://127.0.0.1:$WEB_PORT"

echo "Preparing the database ..."
.venv/bin/python -c 'from core.persistence.config import CERTUS_DATABASE_URL as url; from core.persistence.migrations import run_migrations; run_migrations(url)' \
  >"$LOGS/demo-db.log" 2>&1 || fail "The database setup failed. See $LOGS/demo-db.log"

PIDS=()
stop() {
  trap - EXIT INT TERM
  for pid in "${PIDS[@]:-}"; do [ -n "$pid" ] && kill "$pid" 2>/dev/null; done
  wait 2>/dev/null || true
}
trap stop EXIT
trap 'exit 0' INT TERM

.venv/bin/uvicorn app.api.main:create_app --factory --port "$API_PORT" >"$LOGS/demo-api.log" 2>&1 &
PIDS+=($!)
(cd app/web && exec node node_modules/vite/bin/vite.js --port "$WEB_PORT" --strictPort) >"$LOGS/demo-web.log" 2>&1 &
PIDS+=($!)

for _ in $(seq 1 60); do
  for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null || fail "The app did not start. See the files in $LOGS"; done
  if port_busy "$API_PORT" && { port_busy "$WEB_PORT" || (exec 3<>"/dev/tcp/localhost/$WEB_PORT") 2>/dev/null; }; then
    printf '\nCertus is running: http://localhost:%s\nClick "Open the example". Press Ctrl+C here to stop.\n' "$WEB_PORT"
    wait
    exit 0
  fi
  sleep 1
done
fail "The app did not answer in time. See the files in $LOGS"
