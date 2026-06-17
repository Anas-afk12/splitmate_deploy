#!/usr/bin/env bash
# SplitMate — production server (Railway / VPS)
set -euo pipefail

cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

WORKERS="${GUNICORN_WORKERS:-2}"
PORT="${PORT:-5000}"

pip install -q -r requirements.txt

echo "==> Initializing schema (if needed) …"
python init_db.py

echo "==> Starting SplitMate (gunicorn, ${WORKERS} workers) on 0.0.0.0:${PORT}"
exec gunicorn \
  --bind "0.0.0.0:${PORT}" \
  --workers "${WORKERS}" \
  --threads 2 \
  --timeout 120 \
  --access-logfile - \
  "app:app"
