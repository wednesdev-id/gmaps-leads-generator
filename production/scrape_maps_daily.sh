#!/usr/bin/env bash
# Daily Google Maps scraper — no-agent cron entrypoint (zero LLM tokens).
# Runs the production scraper as a plain script: no model call, no agent loop.
set -euo pipefail

cd "$(dirname "$0")"

# Interpreter needs pandas + playwright + google-api-python-client.
PY="${SCRAPER_PYTHON:-python3}"
[ -x "$PY" ] || command -v "$PY" >/dev/null || { echo "FATAL: interpreter tidak ditemukan: $PY"; exit 1; }

# Config comes from .env next to this script (see .env.example).
if [ -f .env ]; then set -a; . ./.env; set +a; fi

export PYTHONUNBUFFERED=1
: "${LEADS_SPREADSHEET_ID:?LEADS_SPREADSHEET_ID belum diset (lihat .env.example)}"

exec "$PY" scrape_maps.py --limit "${SCRAPE_LIMIT:-50}" "$@"
