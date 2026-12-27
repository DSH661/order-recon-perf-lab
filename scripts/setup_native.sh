#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PYTHON="${PYTHON:-}"
SEED="${SEED:-20260317}"

if [ -z "$PYTHON" ]; then
  for cand in python3.12 python3 python; do
    if command -v "$cand" >/dev/null 2>&1; then
      v="$("$cand" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)"
      if [ "$v" = "3.12" ]; then PYTHON="$cand"; break; fi
    fi
  done
fi
if [ -z "$PYTHON" ]; then
  echo "Python 3.12 not found. pgserver==0.1.4 ships wheels for CPython 3.9-3.12; set PYTHON=/path/to/python3.12." >&2
  exit 1
fi
v="$("$PYTHON" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || true)"
if [ "$v" != "3.12" ]; then
  echo "Python 3.12 is required (found '$v'). pgserver==0.1.4 has no wheel for newer Python versions." >&2
  exit 1
fi

echo "[1/5] Creating .venv-native with $PYTHON"
"$PYTHON" -m venv .venv-native
VPY="$ROOT/.venv-native/bin/python"

echo "[2/5] Installing Python dependencies (Django, DRF, psycopg, pgserver)"
"$VPY" -m pip install --upgrade pip
"$VPY" -m pip install -r requirements.txt
"$VPY" -m pip install --index-url "${PGSERVER_INDEX_URL:-https://pypi.org/simple}" pgserver==0.1.4

echo "[3/5] Starting native PostgreSQL 16 via pgserver"
mkdir -p .native
"$VPY" scripts/native_pg.py --data-dir .native/pgdata --output .native/database_url.txt
ADMIN_URL="$(tr -d '\r\n' < .native/database_url.txt)"
APP_URL="$("$VPY" -c 'import sys,urllib.parse as u; p=u.urlsplit(sys.argv[1]); print(u.urlunsplit((p.scheme,p.netloc,p.path.rsplit("/",1)[0]+"/order_recon",p.query,p.fragment)))' "$ADMIN_URL")"
printf '%s\n' "$APP_URL" > .native/order_recon_url.txt

echo "[4/5] Creating database (if missing) and migrating initial workspace"
"$VPY" scripts/ensure_database.py --admin-url "$ADMIN_URL" --name order_recon
DATABASE_URL="$APP_URL" "$VPY" initial/manage.py migrate --noinput

echo "[5/5] Seeding fixed dataset (seed=$SEED)"
DATABASE_URL="$APP_URL" "$VPY" initial/manage.py seed_data --seed "$SEED"

echo
echo "ADMIN_DATABASE_URL=$ADMIN_URL"
echo "DATABASE_URL=$APP_URL"
echo "Run verification with: bash scripts/run_verifier.sh reference"