#!/usr/bin/env bash
# SplitMate — run full ADMS test suite
set -euo pipefail
cd "$(dirname "$0")"

if [ -f .env ]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

echo "==> Setting up databases …"
bash setup_db.sh

# shellcheck disable=SC1091
source venv/bin/activate 2>/dev/null || { python3 -m venv venv && source venv/bin/activate; }
pip install -q -r requirements.txt

echo ""
python tests/test_all.py
exit $?
