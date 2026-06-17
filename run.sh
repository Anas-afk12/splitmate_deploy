#!/usr/bin/env bash
# SplitMate — start the Flask web app
set -euo pipefail

cd "$(dirname "$0")"

if [ ! -d venv ]; then
  echo "==> Creating virtual environment …"
  python3 -m venv venv
fi

# shellcheck disable=SC1091
source venv/bin/activate

echo "==> Installing dependencies …"
pip install -q -r requirements.txt

echo "==> Checking databases …"
python - <<'PY'
import sys
import db_mysql
import db_mongo

errors = []
try:
    conn = db_mysql.get_connection()
    conn.close()
    print("  MySQL: connected")
except Exception as exc:
    errors.append(f"MySQL: {exc}")
    print(f"  MySQL: FAILED — {exc}")

try:
    db_mongo.get_db()
    print("  MongoDB: connected")
except Exception as exc:
    errors.append(f"MongoDB: {exc}")
    print(f"  MongoDB: FAILED — {exc}")

if errors:
    print()
    print("Fix database connections before starting:")
    print("  1. Start MySQL and MongoDB services")
    print("  2. Run: bash setup_db.sh")
    print("  3. Check credentials in .env")
    sys.exit(1)
PY

echo "==> Starting SplitMate on http://127.0.0.1:5000 (dev — single process)"
echo "    For multiple users in production, use: bash run_prod.sh"
python app.py
