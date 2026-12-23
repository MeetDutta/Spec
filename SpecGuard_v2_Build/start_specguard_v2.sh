#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY_BIN="${SPECGUARD_PYTHON:-/Library/Developer/CommandLineTools/usr/bin/python3}"
if ! command -v "$PY_BIN" >/dev/null 2>&1; then
  PY_BIN="python3"
fi
export SPECGUARD_HOST="${SPECGUARD_HOST:-127.0.0.1}"
export SPECGUARD_PORT="${SPECGUARD_PORT:-8765}"
exec "$PY_BIN" app_v2.py --host "$SPECGUARD_HOST" --port "$SPECGUARD_PORT"
