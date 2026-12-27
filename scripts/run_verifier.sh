#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

if [ "$#" -lt 1 ]; then
  echo "Usage: bash scripts/run_verifier.sh <solution-dir> [output-json] [log-dir]" >&2
  exit 2
fi
SOLUTION_DIR="$1"
OUTPUT_JSON="${2:-$ROOT/verifier/evidence/verify_result.json}"
LOG_DIR="${3:-$ROOT/verifier/evidence/logs}"

if [ -x "$ROOT/.venv-native/bin/python" ]; then
  PYTHON="$ROOT/.venv-native/bin/python"
elif [ -x "$ROOT/.venv/bin/python" ]; then
  PYTHON="$ROOT/.venv/bin/python"
else
  PYTHON="${PYTHON:-python3}"
fi

ADMIN_URL="${VERIFIER_ADMIN_DATABASE_URL:-}"
if [ -z "$ADMIN_URL" ] && [ -f "$ROOT/.native/database_url.txt" ]; then
  ADMIN_URL="$(tr -d '\r\n' < "$ROOT/.native/database_url.txt")"
fi
if [ -z "$ADMIN_URL" ]; then
  ADMIN_URL="postgresql://postgres:postgres@127.0.0.1:5432/postgres"
fi

exec "$PYTHON" verifier/run_verifier.py \
  --solution-dir "$SOLUTION_DIR" \
  --database-admin-url "$ADMIN_URL" \
  --output-json "$OUTPUT_JSON" \
  --log-dir "$LOG_DIR"