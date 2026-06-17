#!/usr/bin/env bash
# SplitMate — initialise MySQL schema from setup.sql
set -euo pipefail

cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

MYSQL_HOST="${MYSQL_HOST:-localhost}"
MYSQL_PORT="${MYSQL_PORT:-3306}"
MYSQL_USER="${MYSQL_USER:-root}"
MYSQL_PASSWORD="${MYSQL_PASSWORD:-}"

echo "==> SplitMate database setup"
echo "    Host: ${MYSQL_HOST}:${MYSQL_PORT}"
echo "    User: ${MYSQL_USER}"

MYSQL_BIN="/usr/local/mysql/bin/mysql"
if [ ! -x "$MYSQL_BIN" ]; then
  MYSQL_BIN="mysql"
fi

MYSQL_CMD=("$MYSQL_BIN" -h "$MYSQL_HOST" -P "$MYSQL_PORT" -u "$MYSQL_USER")
if [ -n "$MYSQL_PASSWORD" ]; then
  MYSQL_CMD+=(-p"$MYSQL_PASSWORD")
fi

if ! "${MYSQL_CMD[@]}" -e "SELECT 1" &>/dev/null; then
  echo "ERROR: Cannot connect to MySQL."
  echo "       Start MySQL first (System Preferences → MySQL → Start, or run mysqld)."
  exit 1
fi

echo "==> Running setup.sql …"
"${MYSQL_CMD[@]}" < setup.sql

echo "==> Running ADMS extensions (views, triggers, procedures) …"
"${MYSQL_CMD[@]}" < adms_extensions.sql

echo "==> Creating indexes (skip if already exist) …"
while IFS= read -r stmt; do
  [ -z "$stmt" ] && continue
  "${MYSQL_CMD[@]}" splitmate -e "$stmt" 2>/dev/null || true
done < adms_indexes.sql

echo "==> Ensuring MongoDB indexes …"
python3 - <<'PY' 2>/dev/null || true
import db_mongo
db_mongo.ensure_indexes()
print("    MongoDB indexes OK")
PY

echo "==> Database ready (MySQL + MongoDB ADMS hybrid)."
