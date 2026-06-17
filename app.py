"""
app.py — SplitMate Flask Web API
Wraps all existing db_mysql / db_mongo / auth logic as REST endpoints.
Run: python app.py
"""
from decimal import Decimal, InvalidOperation
from functools import wraps
from datetime import date, datetime
import bcrypt
from flask import Flask, jsonify, request, session, send_from_directory
import os
from dotenv import load_dotenv
import db_mysql as mysql
import db_mongo as mongo
import trip_planner
import ai_insights
import debt_simplifier
from config import SECRET_KEY, PORT
from mysql.connector import Error as MySQLError
from pymongo.errors import PyMongoError

load_dotenv()

app = Flask(__name__, static_folder="static", static_url_path="")
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    JSON_SORT_KEYS=False,
)

try:
    mongo.ensure_indexes()
except Exception:
    pass  # indexes created on first successful MongoDB connection
# ════════════════════════════════════════════════════════════════
#  Helpers
# ════════════════════════════════════════════════════════════════
def ok(data=None, **kw):
    body = {"ok": True}
    if data is not None:
        body["data"] = data
    body.update(kw)
    return jsonify(body)
def err(msg, status=400):
    return jsonify({"ok": False, "error": msg}), status
@app.errorhandler(MySQLError)
def handle_mysql_error(e):
    app.logger.error(f"MySQL Error: {e}")
    return jsonify({"ok": False, "error": "Database error: Cannot connect to MySQL. Ensure MySQL is running and configured correctly."}), 500
@app.errorhandler(PyMongoError)
def handle_mongo_error(e):
    app.logger.error(f"MongoDB Error: {e}")
    return jsonify({"ok": False, "error": "Database error: Cannot connect to MongoDB. Ensure MongoDB is running and configured correctly."}), 500
@app.errorhandler(Exception)
def handle_generic_error(e):
    app.logger.error(f"Unhandled Exception: {e}")
    return jsonify({"ok": False, "error": f"Internal Server Error: {str(e)}"}), 500
def serial(obj):
    """Make Decimal / date / datetime JSON-serialisable."""
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return str(obj)
    return obj


def rows(lst):
    """Convert a list of dicts that may contain Decimal/date values."""
    return [{k: serial(v) for k, v in row.items()} for row in lst]


def row_dict(d):
    """Convert a single dict that may contain Decimal/date values."""
    return {k: serial(v) for k, v in d.items()}
def require_login(f):
    @wraps(f)
    def wrapper(*a, **kw):
        if "user_id" not in session:
            return err("Not logged in", 401)
        return f(*a, **kw)
    return wrapper
# ════════════════════════════════════════════════════════════════
#  Health
# ════════════════════════════════════════════════════════════════

@app.get("/api/health")
def health():
    mysql_ok, mongo_ok = False, False
    mysql_err, mongo_err = None, None
    try:
        conn = mysql.get_connection()
        conn.close()
        mysql_ok = True
    except Exception as e:
        mysql_err = str(e)
    try:
        mongo.get_db()
        mongo_ok = True
    except Exception as e:
        mongo_err = str(e)
    status = 200 if mysql_ok else 503
    return jsonify({
        "ok": mysql_ok,
        "mysql": {"connected": mysql_ok, "error": mysql_err},
        "mongodb": {"connected": mongo_ok, "error": mongo_err},
        "degraded": mysql_ok and not mongo_ok,
    }), status


# ════════════════════════════════════════════════════════════════
#  Auth
# ════════════════════════════════════════════════════════════════
@app.post("/api/register")
def register():
    body = request.json or {}
    name  = (body.get("name")  or "").strip()
    email = (body.get("email") or "").strip().lower()
    pwd   = body.get("password", "")
    if not name:
        return err("Name is required")
    if not email or "@" not in email:
        return err("Valid email is required")
    if len(pwd) < 6:
        return err("Password must be at least 6 characters")
    if mysql.get_user_by_email(email):
        return err("An account with that email already exists")
    hashed = bcrypt.hashpw(pwd.encode(), bcrypt.gensalt(12)).decode()
    uid = mysql.create_user(name, email, hashed)
    mongo.log_activity(uid, name, "registered", f"Account created ({email})")
    return ok({"message": f"Welcome, {name}! Please log in."})
@app.post("/api/login")
def login():
    body  = request.json or {}
    email = (body.get("email") or "").strip().lower()
    pwd   = body.get("password", "")
    user = mysql.get_user_by_email(email)
    if not user:
        return err("No account found with that email")
    if not bcrypt.checkpw(pwd.encode(), user["password_hash"].encode()):
        return err("Incorrect password")
    session["user_id"] = user["user_id"]
    session["name"]    = user["name"]
    session["email"]   = user["email"]
    mongo.log_activity(user["user_id"], user["name"], "logged_in", "Web login")
    mongo.touch_session(user["user_id"], user["name"], user["email"])
    return ok({"name": user["name"], "email": user["email"], "user_id": user["user_id"]})
@app.post("/api/logout")
def logout():
    uid = session.get("user_id")
    if uid:
        mongo.remove_session(uid)
        mongo.log_activity(uid, session.get("name", ""), "logged_out", "Web logout")
    session.clear()
    return ok({"message": "Logged out"})
@app.get("/api/me")
def me():
    if "user_id" not in session:
        return ok({"user": None})
    mongo.touch_session(session["user_id"], session["name"], session.get("email", ""))
    return ok({"user": {
        "user_id": session["user_id"],
        "name":    session["name"],
        "email":   session["email"],
    }})
# ════════════════════════════════════════════════════════════════
#  Groups
# ════════════════════════════════════════════════════════════════
@app.get("/api/groups")
@require_login
def list_groups():
    groups = mysql.get_user_groups(session["user_id"])
    return ok(rows(groups))
@app.post("/api/groups")
@require_login
def create_group():
    body = request.json or {}
    name = (body.get("name") or "").strip()
    desc = (body.get("description") or "").strip()
    if not name:
        return err("Group name is required")
    gid = mysql.create_group(name, desc, session["user_id"])
    mongo.log_activity(session["user_id"], session["name"], "created_group",
                       f"Created group '{name}' (ID:{gid})")
    return ok({"group_id": gid, "name": name})
@app.post("/api/groups/join")
@require_login
def join_group():
    body = request.json or {}
    try:
        gid = int(body.get("group_id", 0))
    except (ValueError, TypeError):
        return err("group_id must be an integer")
    group = mysql.get_group_by_id(gid)
    if not group:
        return err(f"No group found with ID {gid}")
    if mysql.is_member_of_group(session["user_id"], gid):
        return err("You are already a member of that group")
    mysql.join_group(session["user_id"], gid)
    mongo.log_activity(session["user_id"], session["name"], "joined_group",
                       f"Joined '{group['name']}' (ID:{gid})")
    return ok({"message": f"Joined '{group['name']}'"})
@app.get("/api/groups/<int:gid>/members")
@require_login
def group_members(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    members = mysql.get_group_members(gid)
    return ok(rows(members))


@app.post("/api/groups/<int:gid>/members")
@require_login
def add_group_member(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    email = (body.get("email") or "").strip().lower()
    user_id = body.get("user_id")
    if email:
        user = mysql.get_user_by_email(email)
        if not user:
            return err(f"No user found with email {email}")
        user_id = user["user_id"]
    if not user_id:
        return err("email or user_id is required")
    try:
        user_id = int(user_id)
    except (ValueError, TypeError):
        return err("user_id must be an integer")
    if mysql.is_member_of_group(user_id, gid):
        return err("User is already a member of this group")
    mysql.join_group(user_id, gid)
    u = mysql.get_user_by_id(user_id)
    mongo.log_activity(
        session["user_id"], session["name"], "joined_group",
        f"Added {u['name']} to group {gid}",
    )
    return ok({"message": f"Added {u['name']} to the group", "user_id": user_id})


@app.get("/api/users")
@require_login
def list_users():
    users = mysql.get_all_users()
    return ok(rows(users))
# ════════════════════════════════════════════════════════════════
#  Expenses
# ════════════════════════════════════════════════════════════════
@app.get("/api/groups/<int:gid>/expenses")
@require_login
def list_expenses(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    expenses = mysql.get_expenses_for_group(gid)
    return ok(rows(expenses))
@app.post("/api/groups/<int:gid>/expenses")
@require_login
def add_expense(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    desc = (body.get("description") or "").strip()
    try:
        amount = Decimal(str(body.get("amount", 0)))
        if amount <= 0:
            raise InvalidOperation
    except InvalidOperation:
        return err("Amount must be a positive number")
    if not desc:
        return err("Description is required")

    members = mysql.get_group_members(gid)
    member_ids = [m["user_id"] for m in members]
    n = len(member_ids)
    share = round(amount / n, 2)
    splits = [(uid, share) for uid in member_ids]

    # Multi-payer: [{user_id, amount}, ...] or legacy paid_by
    payers_raw = body.get("payers")
    if payers_raw:
        payers = []
        for p in payers_raw:
            try:
                uid = int(p.get("user_id"))
                amt = Decimal(str(p.get("amount", 0)))
                if amt <= 0:
                    continue
                if uid not in member_ids:
                    return err(f"User {uid} is not a member of this group")
                payers.append((uid, amt))
            except (ValueError, TypeError, InvalidOperation):
                return err("Each payer needs user_id and a positive amount")
        if not payers:
            return err("At least one payer with amount is required")
        payer_total = sum(a for _, a in payers)
        if payer_total != amount:
            return err(
                f"Payer amounts ({float(payer_total):.2f}) must equal"
                f" total bill ({float(amount):.2f})"
            )
        primary = payers[0][0]
    else:
        paid_by = body.get("paid_by")
        if not paid_by:
            return err("paid_by or payers is required")
        if int(paid_by) not in member_ids:
            return err("paid_by is not a member of this group")
        primary = int(paid_by)
        payers = [(primary, amount)]

    try:
        eid = mysql.add_expense(gid, desc, amount, primary, splits, payers=payers)
    except ValueError as exc:
        return err(str(exc))
    mongo.log_activity(session["user_id"], session["name"], "added_expense",
                       f"PKR {amount} for {desc} in group {gid}")
    return ok({
        "expense_id": eid,
        "per_person": float(share),
        "payers": [{"user_id": u, "amount": float(a)} for u, a in payers],
    })
@app.get("/api/expenses/<int:eid>/splits")
@require_login
def expense_splits(eid):
    expense = mysql.get_expense_by_id(eid)
    if not expense:
        return err("Expense not found", 404)
    if not mysql.is_member_of_group(session["user_id"], expense["group_id"]):
        return err("Not a member of this group", 403)
    splits = mysql.get_splits_for_expense(eid)
    return ok(rows(splits))
# ════════════════════════════════════════════════════════════════
#  Balances
# ════════════════════════════════════════════════════════════════
@app.get("/api/groups/<int:gid>/balance")
@require_login
def balance(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    uid = session["user_id"]
    b   = mysql.get_balance_for_user_in_group(uid, gid)
    owe = mysql.get_unsettled_debts_for_user(uid, gid)
    owed = mysql.get_amounts_owed_to_user(uid, gid)
    you_owe_total = sum(Decimal(str(d["amount"])) for d in owe)
    owed_to_you_total = sum(Decimal(str(d["amount"])) for d in owed)
    return ok({
        "paid":        serial(b["paid"]),
        "owed":        serial(b["owed"]),
        "net":         serial(b["net"]),
        "you_owe":     serial(you_owe_total),
        "owed_to_you": serial(owed_to_you_total),
        "debts":       rows(owe),
        "credits":     rows(owed),
    })


@app.post("/api/groups/<int:gid>/settle")
@require_login
def settle_debt(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    split_ids = body.get("split_ids") or []
    paid_to = body.get("paid_to")
    try:
        total_amount = Decimal(str(body.get("total_amount", 0)))
        if total_amount <= 0:
            raise InvalidOperation
    except (InvalidOperation, TypeError):
        return err("total_amount must be a positive number")
    if not split_ids:
        return err("split_ids is required")
    if not paid_to:
        return err("paid_to user_id is required")
    try:
        split_ids = [int(s) for s in split_ids]
        paid_to = int(paid_to)
    except (ValueError, TypeError):
        return err("split_ids and paid_to must be integers")
    mysql.settle_split(
        user_id=session["user_id"],
        group_id=gid,
        split_ids=split_ids,
        total_amount=total_amount,
        paid_to=paid_to,
    )
    mongo.log_activity(
        session["user_id"], session["name"], "settled_debt",
        f"Settled PKR {total_amount} in group {gid}",
    )
    return ok({"message": "Debt settled successfully"})


@app.get("/api/groups/<int:gid>/dashboard")
@require_login
def group_dashboard(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    uid = session["user_id"]
    dash = mysql.get_dashboard_data(uid, gid)
    bal = mysql.get_balance_for_user_in_group(uid, gid)
    debts = mysql.get_unsettled_debts_for_user(uid, gid)
    credits = mysql.get_amounts_owed_to_user(uid, gid)
    expenses = mysql.get_expenses_for_group(gid)
    members = mysql.get_group_members(gid)
    member_ids = [m["user_id"] for m in members]
    activity = mongo.get_all_activity_for_group_members(member_ids, limit=10)
    for entry in activity:
        if "timestamp" in entry:
            entry["timestamp"] = serial(entry["timestamp"])
    return ok({
        "total_expenses": serial(dash["total_expenses"]),
        "your_share": serial(dash["your_share"]),
        "you_owe": serial(dash["you_owe"]),
        "owed_to_you": serial(dash["owed_to_you"]),
        "paid": serial(bal["paid"]),
        "owed": serial(bal["owed"]),
        "net": serial(bal["net"]),
        "debts": rows(debts),
        "credits": rows(credits),
        "recent_expenses": rows(expenses[:10]),
        "member_balances": rows(mysql.get_group_member_balances(gid)),
        "activity": activity,
    })


@app.get("/api/groups/<int:gid>/ledger")
@require_login
def debt_ledger(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    ledger = mysql.get_group_debt_ledger(gid)
    settlements = mysql.get_settlements_for_group(gid)
    return ok({
        "ledger": rows(ledger),
        "settlements": rows(settlements),
    })


@app.get("/api/groups/<int:gid>/member-balances")
@require_login
def member_balances(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    return ok(rows(mysql.get_group_member_balances(gid)))


@app.post("/api/groups/<int:gid>/manual-debt")
@require_login
def manual_debt(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    debtor_id = body.get("debtor_id")
    creditor_id = body.get("creditor_id")
    description = (body.get("description") or "Manual debt").strip()
    try:
        amount = Decimal(str(body.get("amount", 0)))
        if amount <= 0:
            raise InvalidOperation
        debtor_id = int(debtor_id)
        creditor_id = int(creditor_id)
    except (InvalidOperation, ValueError, TypeError):
        return err("debtor_id, creditor_id, and positive amount are required")
    if debtor_id == creditor_id:
        return err("Debtor and creditor must be different people")
    members = [m["user_id"] for m in mysql.get_group_members(gid)]
    if debtor_id not in members or creditor_id not in members:
        return err("Both users must be members of this group")
    eid = mysql.add_manual_debt(gid, debtor_id, creditor_id, amount, description)
    mongo.log_activity(
        session["user_id"], session["name"], "added_expense",
        f"Manual debt PKR {amount}: user {debtor_id} owes {creditor_id}",
    )
    return ok({"expense_id": eid, "message": "Manual debt recorded"})


@app.post("/api/groups/<int:gid>/payments")
@require_login
def record_payment_api(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    payee_id = body.get("paid_to") or body.get("payee_id")
    try:
        amount = Decimal(str(body.get("amount", 0)))
        if amount <= 0:
            raise InvalidOperation
        payee_id = int(payee_id)
    except (InvalidOperation, ValueError, TypeError):
        return err("paid_to and positive amount are required")
    split_ids = body.get("split_ids")
    payer_id = session["user_id"]
    if split_ids:
        mysql.settle_split(payer_id, gid, [int(s) for s in split_ids], amount, payee_id)
    else:
        mysql.record_payment(gid, payer_id, payee_id, amount)
    mongo.log_activity(
        session["user_id"], session["name"], "settled_debt",
        f"Payment PKR {amount} to user {payee_id} in group {gid}",
    )
    return ok({"message": "Payment recorded successfully"})
# ════════════════════════════════════════════════════════════════
#  Trips
# ════════════════════════════════════════════════════════════════
@app.get("/api/groups/<int:gid>/trips")
@require_login
def list_trips(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    trips = mysql.get_trips_for_group(gid)
    return ok(rows(trips))
@app.post("/api/groups/<int:gid>/trips")
@require_login
def create_trip(gid):
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    body = request.json or {}
    destination = (body.get("destination") or "").strip()
    trip_date   = (body.get("trip_date") or "").strip()
    estimated_budget = body.get("estimated_budget")
    if not destination:
        return err("Destination is required")
    if not trip_date:
        return err("Trip date is required")
    tid = mysql.create_trip(
        group_id=gid,
        destination=destination,
        trip_date=trip_date,
        estimated_budget=estimated_budget,
        created_by=session["user_id"],
    )
    mongo.log_activity(session["user_id"], session["name"], "created_trip",
                       f"Created trip to {destination} in group {gid}")
    return ok({"trip_id": tid, "destination": destination})
@app.get("/api/trips/<int:tid>/members")
@require_login
def trip_members(tid):
    trip = mysql.get_trip_by_id(tid)
    if not trip:
        return err("Trip not found", 404)
    if not mysql.is_member_of_group(session["user_id"], trip["group_id"]):
        return err("Not a member of this group", 403)
    members = mysql.get_trip_members(tid)
    return ok(rows(members))


@app.post("/api/trips/<int:tid>/availability")
@require_login
def set_availability(tid):
    trip = mysql.get_trip_by_id(tid)
    if not trip:
        return err("Trip not found", 404)
    if not mysql.is_member_of_group(session["user_id"], trip["group_id"]):
        return err("Not a member of this group", 403)
    body = request.json or {}
    try:
        max_budget = float(body.get("max_budget", 0))
        if max_budget <= 0:
            raise ValueError
    except (ValueError, TypeError):
        return err("max_budget must be a positive number")
    is_available = bool(body.get("is_available", True))
    mysql.upsert_trip_member(
        trip_id=tid,
        user_id=session["user_id"],
        max_budget=max_budget,
        is_available=is_available,
    )
    return ok({"message": "Availability saved"})


@app.get("/api/trips/<int:tid>/summary")
@require_login
def trip_summary(tid):
    trip = mysql.get_trip_by_id(tid)
    if not trip:
        return err("Trip not found", 404)
    if not mysql.is_member_of_group(session["user_id"], trip["group_id"]):
        return err("Not a member of this group", 403)
    summary = mysql.get_trip_summary(tid)
    trip_data = row_dict(summary.get("trip", {}))
    members = rows(summary.get("members", []))
    return ok({
        "trip": trip_data,
        "members": members,
        "available_count": summary.get("available_count", 0),
        "unavailable_count": summary.get("unavailable_count", 0),
        "recommended_budget": serial(summary.get("recommended_budget")),
    })


@app.get("/api/trips/<int:tid>/plan")
@require_login
def trip_plan(tid):
    """Smart trip plan — scores members by budget, debts, and payment history."""
    trip = mysql.get_trip_by_id(tid)
    if not trip:
        return err("Trip not found", 404)
    if not mysql.is_member_of_group(session["user_id"], trip["group_id"]):
        return err("Not a member of this group", 403)
    plan = trip_planner.generate_trip_plan(tid)
    if not plan:
        return err("Could not generate plan", 404)
    trip_data = row_dict(plan.get("trip", {}))
    members = []
    for m in plan.get("members", []):
        members.append({k: serial(v) if isinstance(v, Decimal) else v for k, v in m.items()})
    return ok({
        "trip": trip_data,
        "group_id": plan.get("group_id"),
        "total_group_expenses": serial(plan.get("total_group_expenses")),
        "trip_budget": serial(plan.get("trip_budget")) if plan.get("trip_budget") else None,
        "recommended_budget": serial(plan.get("recommended_budget")) if plan.get("recommended_budget") else None,
        "per_person_estimate": serial(plan.get("per_person_estimate")) if plan.get("per_person_estimate") else None,
        "group_pool": serial(plan.get("group_pool")) if plan.get("group_pool") else None,
        "affordability_pct": plan.get("affordability_pct"),
        "trip_score": plan.get("trip_score"),
        "trip_score_label": plan.get("trip_score_label"),
        "feasible": plan.get("feasible"),
        "verdict": plan.get("verdict"),
        "suggestion": plan.get("suggestion"),
        "action_items": plan.get("action_items", []),
        "cost_breakdown": {k: serial(v) for k, v in (plan.get("cost_breakdown") or {}).items()},
        "budget_tiers": {k: serial(v) for k, v in (plan.get("budget_tiers") or {}).items()},
        "settle_first": plan.get("settle_first", []),
        "recommended_going": plan.get("recommended_going", []),
        "members": members,
        "available_count": plan.get("available_count"),
        "going_count": plan.get("going_count"),
    })


# ════════════════════════════════════════════════════════════════
#  Demo reset
# ════════════════════════════════════════════════════════════════

@app.post("/api/demo/reset")
@require_login
def demo_reset():
    mysql.demo_reset_data()
    mongo.demo_reset_logs()
    session.clear()
    return ok({"message": "Demo data reset. Please register or log in again."})


@app.post("/api/demo/seed")
@require_login
def demo_seed():
    """Reset and seed sample data for terminal/web testing."""
    mysql.demo_reset_data()
    mongo.demo_reset_logs()
    hashed = bcrypt.hashpw("demo123".encode(), bcrypt.gensalt(12)).decode()
    seed = mysql.seed_demo_data([
        ("Ali Hassan", "ali@demo.com", hashed),
        ("Sara Khan", "sara@demo.com", hashed),
    ])
    u1 = seed.get("user_ids", [1])[0]
    mongo.log_activity(u1, "Ali Hassan", "registered", "Demo seed completed")
    return ok({
        "message": "Demo data seeded. Login: ali@demo.com / demo123",
        "seed": {k: serial(v) if isinstance(v, Decimal) else v for k, v in seed.items()},
    })
# ════════════════════════════════════════════════════════════════
#  Preferences
# ════════════════════════════════════════════════════════════════
@app.get("/api/preferences")
@require_login
def get_preferences():
    prefs = mongo.get_preferences(session["user_id"])
    prefs.pop("_id", None)
    return ok(row_dict(prefs))
@app.post("/api/preferences")
@require_login
def update_preferences():
    body = request.json or {}
    allowed = {"preferred_currency", "default_split_method",
                "notifications_enabled", "theme"}
    updates = {k: v for k, v in body.items() if k in allowed}
    if not updates:
        return err("No valid preference fields provided")
    mongo.update_preferences(session["user_id"], updates)
    return ok({"message": "Preferences updated"})


# ════════════════════════════════════════════════════════════════
#  ADMS Database Monitor (MySQL + MongoDB overview)
# ════════════════════════════════════════════════════════════════

@app.get("/api/admin/db-overview")
@require_login
def admin_db_overview():
    """Hybrid DB stats: MySQL tables, MongoDB logs, online users."""
    mysql_counts = mysql.get_mysql_table_counts()
    mongo_stats = mongo.get_log_stats()
    online = mongo.get_online_users(5)
    schema = mysql.get_adms_schema_info()
    for u in online:
        if u.get("last_seen"):
            u["last_seen"] = serial(u["last_seen"])
        if u.get("logged_in_at"):
            u["logged_in_at"] = serial(u["logged_in_at"])
    return ok({
        "architecture": "hybrid",
        "mysql": {
            "connected": True,
            "table_counts": {k: serial(v) for k, v in mysql_counts.items()},
            "adms_features": schema,
        },
        "mongodb": {
            "connected": True,
            "database": mongo.get_db().name,
            "collections": ["activity_logs", "user_preferences", "active_sessions"],
            "stats": mongo_stats,
        },
        "online_users": online,
    })


@app.get("/api/admin/logs")
@require_login
def admin_logs():
    """Recent MongoDB activity logs."""
    limit = min(int(request.args.get("limit", 50)), 200)
    logs = mongo.get_all_logs(limit)
    for doc in logs:
        if doc.get("timestamp"):
            doc["timestamp"] = serial(doc["timestamp"])
    return ok(logs)


@app.get("/api/admin/audit-trail")
@require_login
def admin_audit_trail():
    """MySQL trigger-based audit trail."""
    limit = min(int(request.args.get("limit", 50)), 200)
    rows_data = mysql.get_audit_trail(limit)
    return ok(rows(rows_data))


@app.get("/api/admin/online")
@require_login
def admin_online():
    """Who is online right now."""
    minutes = min(int(request.args.get("minutes", 5)), 60)
    users = mongo.get_online_users(minutes)
    for u in users:
        if u.get("last_seen"):
            u["last_seen"] = serial(u["last_seen"])
        if u.get("logged_in_at"):
            u["logged_in_at"] = serial(u["logged_in_at"])
    return ok({"count": len(users), "users": users})


# ════════════════════════════════════════════════════════════════
#  AI Insights
# ════════════════════════════════════════════════════════════════

@app.get("/api/groups/<int:gid>/ai-insights")
@require_login
def group_ai_insights(gid):
    """
    LLM-powered insights for a group.
    Analyses expenses, balances, member behaviour, and trip feasibility.
    Returns markdown-formatted natural language analysis from Claude.
    """
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)

    result = ai_insights.generate_group_insights(
        group_id=gid,
        user_id=session["user_id"],
        user_name=session["name"],
    )

    if not result["ok"]:
        return err(result.get("error", "AI insights unavailable"), 503)

    mongo.log_activity(
        session["user_id"], session["name"],
        "ai_insights", f"Generated AI insights for group {gid}",
    )

    return ok({
        "insights":        result["insights"],
        "context_summary": result["context_summary"],
    })


# ════════════════════════════════════════════════════════════════
#  Delete Trip
# ════════════════════════════════════════════════════════════════
@app.delete("/api/trips/<int:tid>")
@require_login
def delete_trip(tid):
    trip = mysql.get_trip_by_id(tid)
    if not trip:
        return err("Trip not found", 404)
    if not mysql.is_member_of_group(session["user_id"], trip["group_id"]):
        return err("Not a member of this group", 403)
    mysql.delete_trip(tid)
    return ok({"message": "Trip deleted"})

# ════════════════════════════════════════════════════════════════
#  Debt Simplification
# ════════════════════════════════════════════════════════════════
@app.get("/api/groups/<int:gid>/simplify-debts")
@require_login
def simplify_group_debts(gid):
    """Minimum cash flow algorithm — reduces transactions to minimum needed."""
    if not mysql.is_member_of_group(session["user_id"], gid):
        return err("Not a member of this group", 403)
    result = debt_simplifier.simplify_debts(gid)
    return ok(result)

# ════════════════════════════════════════════════════════════════
#  Serve frontend
# ════════════════════════════════════════════════════════════════
@app.get("/")
def index():
    return send_from_directory(app.static_folder, "index.html")


@app.route('/api/chat', methods=['POST'])
def chat():
    try:
        import requests as http_requests
        data = request.get_json()
        message = data.get('message', '')
        history = data.get('history', [])
        context = data.get('context', '')

        messages = history[-6:] if len(history) > 6 else history

        system_msg = {
            "role": "system",
            "content": f"You are SplitMate AI, a friendly assistant for a group expense splitting app. {context} Be concise, use PKR currency, and give actionable advice."
        }

        groq_messages = [system_msg] + [
            {"role": m["role"], "content": m["content"]} for m in messages
        ]

        resp = http_requests.post(
            "https://api.groq.com/openai/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {os.environ.get('GROQ_API_KEY')}",
                "Content-Type": "application/json"
            },
            json={
                "model": "llama-3.3-70b-versatile",
                "messages": groq_messages,
                "max_tokens": 300
            },
            timeout=30
        )
        resp.raise_for_status()
        reply = resp.json()["choices"][0]["message"]["content"]
        return jsonify({"ok": True, "reply": reply})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500
if __name__ == "__main__":
    print("  Checking database connections…", end=" ", flush=True)
    try:
        conn = mysql.get_connection()
        conn.close()
        mongo.get_db()
        mongo.ensure_indexes()
        print("OK")
    except Exception as exc:
        print(f"FAILED\n  Error: {exc}")
        print("  Ensure MySQL and MongoDB are running, then run: bash setup_db.sh")
    app.run(debug=False, host="0.0.0.0", port=PORT, threaded=True)
