"""
dashboard.py — Full group summary and user preference management.
Dashboard sections:
  1. Group financial overview (MySQL)
  2. Full expense history table (MySQL)
  3. Last 10 activity logs for group members (MongoDB)
Preferences:
  • View from MongoDB
  • Update currency, split method, notifications (upserted to MongoDB)
"""
import traceback
from datetime import timezone
from tabulate import tabulate
import db_mysql as mysql
import db_mongo as mongo
from auth import require_session
from groups import pick_group_for_feature
from logger import get_logger

log = get_logger(__name__)


# ------------------------------------------------------------------
# Dashboard
# ------------------------------------------------------------------

def show_dashboard() -> None:
    """Print the full dashboard for a selected group."""
    session = require_session()
    print("\n--- Group Dashboard ---")
    try:
        group = pick_group_for_feature("Select group for dashboard")
        if not group:
            return

        group_id = group["group_id"]
        user_id  = session["user_id"]
        currency = _get_currency(user_id)

        # Use the single aggregate function
        data = mysql.get_dashboard_data(user_id, group_id)
        total_expenses   = float(data["total_expenses"])
        personal_share   = float(data["your_share"])
        total_i_owe      = float(data["you_owe"])
        total_owed_to_me = float(data["owed_to_you"])

        print(f"\n{'='*60}")
        print(f"  DASHBOARD — {group['group_name']}")
        print(f"{'='*60}")
        summary_rows = [
            ["Total Group Expenses",         f"{currency} {total_expenses:,.2f}"],
            ["Your Personal Share",          f"{currency} {personal_share:,.2f}"],
            ["You Owe (unsettled)",          f"{currency} {total_i_owe:,.2f}"],
            ["Others Owe You (unsettled)",   f"{currency} {total_owed_to_me:,.2f}"],
        ]
        print(tabulate(summary_rows, tablefmt="rounded_outline"))

        # ── Expense history ────────────────────────────────────────────
        expenses = mysql.get_expenses_for_group(group_id)
        if expenses:
            print(f"\n  📋 Full Expense History:")
            headers = ["ID", "Description", "Amount (PKR)", "Paid By", "Date"]
            rows = [
                [
                    e["expense_id"],
                    e["description"],
                    f"{float(e['amount']):,.2f}",
                    e["paid_by_name"],
                    str(e["created_at"])[:16],
                ]
                for e in expenses
            ]
            print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))
        else:
            print("\n  No expenses recorded yet for this group.")

        # ── MongoDB: last 10 activity logs for group members ──────────
        members    = mysql.get_group_members(group_id)
        member_ids = [m["user_id"] for m in members]
        logs       = mongo.get_all_activity_for_group_members(member_ids, limit=10)
        if logs:
            print(f"\n  📜 Recent Activity (last 10 events):")
            headers = ["User", "Action", "Details", "When"]
            rows = [
                [
                    entry.get("user_name", "?"),
                    entry.get("action", "?"),
                    _truncate(entry.get("details", ""), 45),
                    _fmt_ts(entry.get("timestamp")),
                ]
                for entry in logs
            ]
            print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))
        else:
            print("\n  No activity logs available yet.")

        print(f"{'='*60}\n")

    except Exception as exc:
        log.error("show_dashboard() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not load dashboard: {exc}")


# ------------------------------------------------------------------
# Preferences
# ------------------------------------------------------------------

def view_preferences() -> None:
    """Display the logged-in user's preferences from MongoDB."""
    session = require_session()
    print("\n--- My Preferences ---")
    try:
        prefs = mongo.get_preferences(session["user_id"])
        rows = [
            ["Preferred Currency",   prefs.get("preferred_currency", "PKR")],
            ["Default Split Method", prefs.get("default_split_method", "equal")],
            ["Notifications",        "On" if prefs.get("notifications_enabled", True) else "Off"],
            ["Theme",                prefs.get("theme", "dark")],
            ["Last Updated",         _fmt_ts(prefs.get("last_updated"))],
        ]
        print(tabulate(rows, headers=["Setting", "Value"], tablefmt="rounded_outline"))
    except Exception as exc:
        log.error("view_preferences() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not load preferences: {exc}")


def update_preferences() -> None:
    """Interactive menu to update user preferences (upserted to MongoDB)."""
    session = require_session()
    print("\n--- Update Preferences ---")
    try:
        prefs   = mongo.get_preferences(session["user_id"])
        updates = {}

        # Currency
        curr = input(
            f"Preferred currency [{prefs.get('preferred_currency', 'PKR')}] "
            "(leave blank to keep): "
        ).strip().upper()
        if curr:
            updates["preferred_currency"] = curr

        # Split method
        methods      = ["equal", "percentage", "custom"]
        current_meth = prefs.get("default_split_method", "equal")
        print(f"  Split methods: {', '.join(methods)}")
        meth = input(f"Default split method [{current_meth}] (leave blank to keep): ").strip().lower()
        if meth:
            if meth not in methods:
                print(f"[!] Unknown method '{meth}'. Valid options: {', '.join(methods)}.")
            else:
                updates["default_split_method"] = meth

        # Notifications
        current_notif = "on" if prefs.get("notifications_enabled", True) else "off"
        notif = input(
            f"Notifications [{current_notif}] (on/off, leave blank to keep): "
        ).strip().lower()
        if notif in ("on", "off"):
            updates["notifications_enabled"] = notif == "on"
        elif notif:
            print("[!] Enter 'on' or 'off'.")

        # Theme
        themes        = ["dark", "light"]
        current_theme = prefs.get("theme", "dark")
        theme = input(
            f"Theme [{current_theme}] (dark/light, leave blank to keep): "
        ).strip().lower()
        if theme:
            if theme not in themes:
                print(f"[!] Unknown theme '{theme}'. Valid options: {', '.join(themes)}.")
            else:
                updates["theme"] = theme

        if not updates:
            print("No changes made.")
            return

        mongo.update_preferences(session["user_id"], updates)
        print(f"\n[✓] Preferences updated: {list(updates.keys())}")

    except Exception as exc:
        log.error("update_preferences() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not update preferences: {exc}")


# ------------------------------------------------------------------
# Private helpers
# ------------------------------------------------------------------

def _get_currency(user_id: int) -> str:
    try:
        prefs = mongo.get_preferences(user_id)
        return prefs.get("preferred_currency", "PKR")
    except Exception:
        return "PKR"


def _truncate(text: str, max_len: int) -> str:
    return text if len(text) <= max_len else text[:max_len - 1] + "…"


def _fmt_ts(ts) -> str:
    if ts is None:
        return "N/A"
    try:
        if hasattr(ts, "strftime"):
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            return ts.strftime("%Y-%m-%d %H:%M")
        return str(ts)[:16]
    except Exception:
        return str(ts)