#!/usr/bin/env python3
"""
SplitMate — Full test suite (ADMS project validation).

Tests: MySQL + MongoDB connections, auth, groups, expenses, balances,
ledger, trips, AI planner, admin monitor, multi-user concurrency.

Run:  python tests/test_all.py
  or: bash run_tests.sh
"""
from __future__ import annotations

import json
import sys
import threading
import traceback
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import bcrypt
import db_mysql as mysql
import db_mongo as mongo
import trip_planner

# ── Test runner ────────────────────────────────────────────────────
_pass = 0
_fail = 0
_results: list[tuple[str, bool, str]] = []


def record(name: str, ok: bool, detail: str = "") -> None:
    global _pass, _fail
    if ok:
        _pass += 1
        print(f"  ✓ {name}")
    else:
        _fail += 1
        print(f"  ✗ {name}" + (f" — {detail}" if detail else ""))
    _results.append((name, ok, detail))


def section(title: str) -> None:
    print(f"\n{'─' * 50}\n  {title}\n{'─' * 50}")


# ── 1. Database connections ────────────────────────────────────────
def test_db_connections() -> None:
    section("1. Database Connections")
    try:
        conn = mysql.get_connection()
        conn.close()
        record("MySQL connection pool", True)
    except Exception as exc:
        record("MySQL connection pool", False, str(exc))

    try:
        db = mongo.get_db()
        db.command("ping")
        mongo.ensure_indexes()
        record("MongoDB connection + indexes", True)
    except Exception as exc:
        record("MongoDB connection + indexes", False, str(exc))


# ── 2. ADMS schema features ────────────────────────────────────────
def test_adms_schema() -> None:
    section("2. ADMS Schema (views, triggers, procedures)")
    info = mysql.get_adms_schema_info()
    record("MySQL views installed", len(info.get("views", [])) >= 3,
           f"found: {info.get('views')}")
    record("Stored procedure sp_group_summary", "sp_group_summary" in info.get("procedures", []))
    record("Audit triggers installed", len(info.get("triggers", [])) >= 2,
           f"found: {info.get('triggers')}")
    record("Secondary indexes", info.get("indexes_count", 0) > 5,
           f"count={info.get('indexes_count')}")


# ── 3. Flask API (full flow) ───────────────────────────────────────
def test_api_flow() -> None:
    section("3. API Endpoints (Flask test client)")
    import app as app_module

    app = app_module.app
    app.config["TESTING"] = True

    # Reset demo data
    mysql.demo_reset_data()
    mongo.demo_reset_logs()
    hashed = bcrypt.hashpw(b"test1234", bcrypt.gensalt(12)).decode()
    seed = mysql.seed_demo_data([
        ("Test Ali", "testali@test.com", hashed),
        ("Test Sara", "testsara@test.com", hashed),
    ])
    gid = seed["group_id"]
    u1, u2 = seed["user_ids"]
    tid = seed["trip_id"]

    def login_client(email: str):
        c = app.test_client()
        r = c.post("/api/login", json={"email": email, "password": "test1234"})
        detail = r.get_data(as_text=True)[:120]
        record(f"Login {email}", r.status_code == 200, detail)
        return c

    c1 = login_client("testali@test.com")
    c2 = login_client("testsara@test.com")

    def get(c, path):
        return c.get(path)

    def post(c, path, body=None):
        return c.post(path, json=body or {}, content_type="application/json")

    # Health
    r = app.test_client().get("/api/health")
    data = r.get_json()
    record("GET /api/health", r.status_code == 200 and data.get("ok"), str(data))

    # Groups
    r = get(c1, "/api/groups")
    record("GET /api/groups", r.status_code == 200)

    r = post(c1, "/api/groups", {"name": "Weekend Trip", "description": "Test"})
    record("POST /api/groups", r.status_code == 200)

    # Users
    r = get(c1, "/api/users")
    record("GET /api/users", r.status_code == 200 and len(r.get_json()["data"]) >= 2)

    # Expenses — single payer
    r = post(c1, f"/api/groups/{gid}/expenses", {
        "description": "Dinner", "amount": 1000, "paid_by": u1,
    })
    record("POST expense (single payer)", r.status_code == 200, r.get_data(as_text=True)[:100])

    # Expenses — multi payer
    r = post(c1, f"/api/groups/{gid}/expenses", {
        "description": "Hotel", "amount": 600,
        "payers": [{"user_id": u1, "amount": 400}, {"user_id": u2, "amount": 200}],
    })
    record("POST expense (multi payer)", r.status_code == 200)

    # Balances & ledger
    r = get(c1, f"/api/groups/{gid}/balance")
    record("GET /api/groups/.../balance", r.status_code == 200)

    r = get(c1, f"/api/groups/{gid}/member-balances")
    record("GET member-balances", r.status_code == 200)

    r = get(c1, f"/api/groups/{gid}/ledger")
    record("GET ledger", r.status_code == 200)

    r = get(c1, f"/api/groups/{gid}/dashboard")
    record("GET dashboard", r.status_code == 200)

    # Settle
    bal = r.get_json() if False else get(c1, f"/api/groups/{gid}/balance").get_json()
    # Try settle if there's debt
    r = post(c1, f"/api/groups/{gid}/settle", {"paid_to": u2, "amount": 100})
    record("POST settle", r.status_code in (200, 400), r.get_data(as_text=True)[:80])

    # Trips
    r = get(c1, f"/api/groups/{gid}/trips")
    record("GET trips", r.status_code == 200)

    r = post(c1, f"/api/trips/{tid}/availability", {"max_budget": 12000, "is_available": True})
    record("POST trip availability (user1)", r.status_code == 200)

    r = post(c2, f"/api/trips/{tid}/availability", {"max_budget": 8000, "is_available": True})
    record("POST trip availability (user2)", r.status_code == 200)

    r = get(c1, f"/api/trips/{tid}/summary")
    record("GET trip summary", r.status_code == 200)

    r = get(c1, f"/api/trips/{tid}/plan")
    plan = r.get_json()
    record("GET trip AI plan", r.status_code == 200 and plan["data"].get("members"),
           plan.get("data", {}).get("verdict", "")[:60])

    # Preferences
    r = post(c1, "/api/preferences", {"theme": "dark", "preferred_currency": "PKR"})
    record("POST preferences", r.status_code == 200)

    # Admin / Database monitor
    r = get(c1, "/api/admin/db-overview")
    ov = r.get_json()
    record("GET admin/db-overview", r.status_code == 200 and ov["data"].get("mysql"),
           str(list(ov.get("data", {}).keys())))

    r = get(c1, "/api/admin/logs?limit=10")
    record("GET admin/logs", r.status_code == 200)

    r = get(c1, "/api/admin/online")
    record("GET admin/online", r.status_code == 200)

    r = get(c1, "/api/admin/audit-trail")
    record("GET admin/audit-trail", r.status_code == 200)

    # Audit trail should have entries from expenses
    audit = mysql.get_audit_trail(10)
    record("MySQL audit_trail populated", len(audit) >= 1, f"rows={len(audit)}")

    # Stored procedure
    sp = mysql.get_group_summary_sp(gid)
    record("CALL sp_group_summary", sp is not None and sp.get("group_id") == gid,
           str(sp))

    return c1, c2, gid, u1, u2, tid


# ── 4. Trip planner engine ─────────────────────────────────────────
def test_trip_planner(tid: int) -> None:
    section("4. Trip Planner Engine")
    plan = trip_planner.generate_trip_plan(tid)
    record("generate_trip_plan returns data", bool(plan), str(plan.keys()) if plan else "")
    if plan:
        record("Has verdict", bool(plan.get("verdict")))
        record("Member scores", len(plan.get("members", [])) >= 2)
        scores = [m["readiness_score"] for m in plan["members"]]
        record("Scores in 0-100", all(0 <= s <= 100 for s in scores), str(scores))


# ── 5. Multi-user concurrency ────────────────────────────────────
def test_concurrent_users(gid: int, u1: int, u2: int) -> None:
    section("5. Multi-User Concurrency")
    import app as app_module
    app = app_module.app
    app.config["TESTING"] = True
    errors: list[str] = []
    lock = threading.Lock()

    def worker(user_email: str, n: int):
        try:
            c = app.test_client()
            c.post("/api/login", json={"email": user_email, "password": "test1234"})
            for i in range(n):
                r = c.get(f"/api/groups/{gid}/expenses")
                if r.status_code != 200:
                    with lock:
                        errors.append(f"{user_email} expenses {r.status_code}")
                r = c.get(f"/api/groups/{gid}/balance")
                if r.status_code != 200:
                    with lock:
                        errors.append(f"{user_email} balance {r.status_code}")
        except Exception as exc:
            with lock:
                errors.append(f"{user_email}: {exc}")

    threads = [
        threading.Thread(target=worker, args=("testali@test.com", 8)),
        threading.Thread(target=worker, args=("testsara@test.com", 8)),
        threading.Thread(target=worker, args=("testali@test.com", 8)),
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    record("Concurrent requests (3 threads × 16 calls)", len(errors) == 0,
           "; ".join(errors[:3]) if errors else "")

    # Online users tracking
    online = mongo.get_online_users(5)
    record("MongoDB active_sessions tracking", len(online) >= 1, f"online={len(online)}")

    stats = mongo.get_log_stats()
    record("MongoDB log stats", stats.get("total_logs", 0) > 0,
           f"total={stats.get('total_logs')}")


# ── 6. MongoDB collections ─────────────────────────────────────────
def test_mongo_collections() -> None:
    section("6. MongoDB Collections")
    db = mongo.get_db()
    cols = set(db.list_collection_names())
    record("activity_logs collection", "activity_logs" in cols)
    record("active_sessions collection", "active_sessions" in cols)
    record("user_preferences collection", "user_preferences" in cols)


# ── Main ───────────────────────────────────────────────────────────
def main() -> int:
    print("\n" + "=" * 50)
    print("  SplitMate — Full Test Suite (ADMS)")
    print("=" * 50)

    try:
        test_db_connections()
        test_adms_schema()
        _, _, gid, u1, u2, tid = test_api_flow()
        test_trip_planner(tid)
        test_concurrent_users(gid, u1, u2)
        test_mongo_collections()
    except Exception:
        print("\nFATAL ERROR:")
        traceback.print_exc()
        return 1

    print("\n" + "=" * 50)
    print(f"  RESULTS: {_pass} passed, {_fail} failed")
    print("=" * 50 + "\n")

    if _fail:
        print("Failed tests:")
        for name, ok, detail in _results:
            if not ok:
                print(f"  • {name}: {detail}")
        return 1
    print("All tests passed ✓")
    return 0


if __name__ == "__main__":
    sys.exit(main())
