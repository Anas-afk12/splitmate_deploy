"""
trips.py — Trip creation, member availability, and trip summary.
System logic for recommended budget:
  1. Filter to available members only.
  2. Find the minimum max_budget among available members.
  3. Recommended budget = that minimum (the group can afford up to that amount
     without any available member being over-budget).
"""
import traceback
from datetime import datetime
from tabulate import tabulate
import db_mysql as mysql
import db_mongo as mongo
from auth import require_session
from groups import pick_group_for_feature
from logger import get_logger
log = get_logger(__name__)
def create_trip() -> None:
    """Create a new trip for a group."""
    session = require_session()
    print("\n--- Create Trip ---")
    try:
        group = pick_group_for_feature("Select group for the trip")
        if not group:
            return
        destination = input("Destination: ").strip()
        if not destination:
            print("[!] Destination cannot be empty.")
            return
        date_raw = input("Trip date (YYYY-MM-DD): ").strip()
        try:
            datetime.strptime(date_raw, "%Y-%m-%d")
        except ValueError:
            print("[!] Invalid date format. Use YYYY-MM-DD.")
            return
        budget_raw = input("Estimated group budget (PKR, leave blank to skip): ").strip()
        estimated_budget = None
        if budget_raw:
            try:
                estimated_budget = float(budget_raw)
                if estimated_budget <= 0:
                    raise ValueError("Must be positive.")
            except ValueError as ve:
                print(f"[!] Invalid budget: {ve}")
                return
        # create_trip(group_id, destination, trip_date, estimated_budget, created_by)
        trip_id = mysql.create_trip(
            group_id=group["group_id"],
            destination=destination,
            trip_date=date_raw,
            estimated_budget=estimated_budget,
            created_by=session["user_id"],      # was missing before
        )
        mongo.log_activity(
            user_id=session["user_id"],
            user_name=session["name"],
            action="created_trip",
            details=(
                f"Created trip to {destination} on {date_raw} "
                f"for group '{group['group_name']}' (Trip ID: {trip_id})"
            ),
        )
        print(f"\n[✓] Trip to '{destination}' created! Trip ID: {trip_id}")
        print("    Members can now set their availability and max budget.")
    except Exception as exc:
        log.error("create_trip() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not create trip: {exc}")
def set_my_availability() -> None:
    """Let the current user set their budget and availability for a trip."""
    session = require_session()
    print("\n--- Set My Trip Availability ---")
    try:
        group = pick_group_for_feature("Select group for trip availability")
        if not group:
            return
        group_id = group["group_id"]
        # List trips for this group.
        trips = mysql.get_trips_for_group(group_id)
        if not trips:
            print(f"[!] No trips found for '{group['group_name']}'.")
            return
        headers = ["#", "Trip ID", "Destination", "Date", "Est. Budget"]
        rows = [
            [i + 1, t["trip_id"], t["destination"], str(t["trip_date"]),
             f"PKR {float(t['estimated_budget']):,.2f}" if t["estimated_budget"] else "N/A"]
            for i, t in enumerate(trips)
        ]
        print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))
        choice = input("Select trip number (0 to cancel): ").strip()
        if not choice or choice == "0":
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(trips)):
            print(f"[!] Please enter a number between 1 and {len(trips)}.")
            return
        trip = trips[int(choice) - 1]
        # Check if user is actually in this group.
        # Check if user is actually in this group (redundant but safe).
        if not mysql.is_member_of_group(session["user_id"], group_id):
            print("[!] You are not a member of this group.")
            return
        budget_raw = input("Your max budget for this trip (PKR): ").strip()
        try:
            max_budget = float(budget_raw)
            if max_budget <= 0:
                raise ValueError("Budget must be a positive number.")
        except ValueError:
            print("[!] Invalid amount. Please enter a positive number.")
            return
        avail_raw = input("Are you available? (y/n): ").strip().lower()
        is_available = avail_raw == "y"
        mysql.upsert_trip_member(
            trip_id=trip["trip_id"],
            user_id=session["user_id"],
            max_budget=max_budget,
            is_available=is_available,
        )
        status = "available" if is_available else "unavailable"
        print(f"\n[✓] Saved: you are {status} for trip to '{trip['destination']}' "
              f"with a max budget of PKR {max_budget:,.2f}.")
    except Exception as exc:
        log.error("set_my_availability() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not save availability: {exc}")
def view_trip_summary() -> None:
    """Display the full summary for a trip, including recommended budget."""
    session = require_session()  # noqa: F841
    print("\n--- Trip Summary ---")
    try:
        group = pick_group_for_feature("Select group to view trip summary")
        if not group:
            return
        group_id = group["group_id"]
        trips = mysql.get_trips_for_group(group_id)
        if not trips:
            print(f"[!] No trips found for '{group['group_name']}'.")
            return
        headers = ["#", "Trip ID", "Destination", "Date", "Est. Budget"]
        rows = [
            [i + 1, t["trip_id"], t["destination"], str(t["trip_date"]),
             f"PKR {float(t['estimated_budget']):,.2f}" if t["estimated_budget"] else "N/A"]
            for i, t in enumerate(trips)
        ]
        print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))
        choice = input("Select trip number (0 to cancel): ").strip()
        if not choice or choice == "0":
            return
        if not choice.isdigit() or not (1 <= int(choice) <= len(trips)):
            print(f"[!] Please enter a number between 1 and {len(trips)}.")
            return
        trip = trips[int(choice) - 1]
        _print_trip_summary(trip)
    except Exception as exc:
        log.error("view_trip_summary() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not load trip summary: {exc}")
# ------------------------------------------------------------------
# Internal helper
# ------------------------------------------------------------------
def _print_trip_summary(trip: dict) -> None:
    trip_id     = trip["trip_id"]
    destination = trip["destination"]
    trip_date   = trip["trip_date"]
    est_budget  = trip["estimated_budget"]
    members = mysql.get_trip_members(trip_id)
    print(f"\n{'='*55}")
    print(f"  TRIP SUMMARY — {destination}")
    print(f"{'='*55}")
    print(f"  Trip ID          : {trip_id}")
    print(f"  Date             : {trip_date}")
    print(f"  Estimated Budget : {'PKR ' + f'{float(est_budget):,.2f}' if est_budget else 'Not set'}")
    print()
    if not members:
        print("  No members have set their availability yet.")
        return
    # ── Member table ──────────────────────────────────────────────────
    headers = ["Name", "Max Budget (PKR)", "Available?"]
    rows = [
        [
            m["name"],
            f"{float(m['max_budget']):,.2f}" if m["max_budget"] is not None else "N/A",
            "Yes" if m["is_available"] else "No",
        ]
        for m in members
    ]
    print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))
    available = [m for m in members if m["is_available"]]
    not_available = [m for m in members if not m["is_available"]]
    print(f"\n  Available members  : {len(available)}")
    print(f"  Unavailable members: {len(not_available)}")
    if not available:
        print("\n  ⚠️  No members are available for this trip!")
        return
    budgets = [float(m["max_budget"]) for m in available if m["max_budget"] is not None]
    if not budgets:
        print("\n  ⚠️  No available members have set a budget yet.")
        return
    recommended = min(budgets)
    print(f"\n  Recommended Budget : PKR {recommended:,.2f}")
    print(f"  (Set by the most budget-constrained available member)")
    if not_available:
        names = ", ".join(m["name"] for m in not_available)
        print(f"\n  Members NOT joining: {names}")
    print(f"\n  Members going      :")
    for m in available:
        if m["max_budget"] is None:
            print(f"    • {m['name']:20s} — budget not set")
        else:
            fit = "✅ fits" if float(m["max_budget"]) >= recommended else "⚠️  tight"
            print(f"    • {m['name']:20s} — PKR {float(m['max_budget']):,.2f}  {fit}")
    print(f"{'='*55}\n")