"""
groups.py — Group creation, joining, listing, and member viewing.
"""
import traceback
from tabulate import tabulate
import db_mysql as mysql
import db_mongo as mongo
from auth import require_session
from logger import get_logger

log = get_logger(__name__)


def _pick_group(user_id: int, prompt: str = "Select a group") -> dict | None:
    """
    Display the user's groups and return the chosen group dict,
    or None if they cancel.
    """
    groups = mysql.get_user_groups(user_id)
    if not groups:
        print("\n[!] You are not a member of any group yet.")
        return None

    headers = ["#", "Group ID", "Group Name", "Created By", "Created At"]
    rows = [
        [i + 1, g["group_id"], g["group_name"], g["creator_name"],
         str(g["created_at"])[:16]]
        for i, g in enumerate(groups)
    ]
    print(f"\n--- {prompt} ---")
    print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

    choice = input("Enter number (0 to cancel): ").strip()
    if not choice or choice == "0":
        return None
    if not choice.isdigit():
        print("[!] Please enter a number.")
        return None
    try:
        idx = int(choice) - 1
        if 0 <= idx < len(groups):
            return groups[idx]
        print("[!] Invalid selection.")
        return None
    except ValueError:
        print("[!] Please enter a number.")
        return None


def create_group() -> None:
    """Prompt for a group name and create it in MySQL."""
    session = require_session()
    print("\n--- Create Group ---")
    try:
        name = input("Group name: ").strip()
        if not name:
            print("[!] Group name cannot be empty.")
            return

        desc = input("Description (optional): ").strip()
        # create_group(name, description, created_by)
        group_id = mysql.create_group(name, desc, session["user_id"])

        mongo.log_activity(
            user_id=session["user_id"],
            user_name=session["name"],
            action="created_group",
            details=f"Created group '{name}' (ID: {group_id})",
        )
        print(f"\n[✓] Group '{name}' created! Group ID: {group_id}")

    except Exception as exc:
        log.error("create_group() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not create group: {exc}")


def join_group() -> None:
    """Join an existing group by entering its group_id."""
    session = require_session()
    print("\n--- Join Group ---")
    try:
        raw = input("Enter Group ID to join: ").strip()
        if not raw.lstrip("-").isdigit() or int(raw) <= 0:
            print("[!] Group ID must be a positive number.")
            return

        group_id = int(raw)
        group = mysql.get_group_by_id(group_id)
        if not group:
            print(f"[!] No group found with ID {group_id}.")
            return

        # Check membership before attempting insert to give a precise message.
        if mysql.is_member_of_group(session["user_id"], group_id):
            print("[!] You are already a member of that group.")
            return

        # join_group(user_id, group_id)
        mysql.join_group(session["user_id"], group_id)

        mongo.log_activity(
            user_id=session["user_id"],
            user_name=session["name"],
            action="joined_group",
            details=f"Joined group '{group['name']}' (ID: {group_id})",
        )
        print(f"\n[✓] You have joined '{group['name']}'!")

    except Exception as exc:
        log.error("join_group() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not join group: {exc}")


def list_my_groups() -> None:
    """Display all groups the logged-in user belongs to."""
    session = require_session()
    print("\n--- My Groups ---")
    try:
        groups = mysql.get_user_groups(session["user_id"])
        if not groups:
            print("You are not a member of any group yet.")
            return

        headers = ["Group ID", "Group Name", "Created By", "Created At"]
        rows = [
            [g["group_id"], g["group_name"], g["creator_name"], str(g["created_at"])[:16]]
            for g in groups
        ]
        print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

    except Exception as exc:
        log.error("list_my_groups() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not fetch groups: {exc}")


def view_group_members() -> None:
    """Select a group and display all its members."""
    session = require_session()
    try:
        group = _pick_group(session["user_id"], prompt="Select group to view members")
        if not group:
            return

        members = mysql.get_group_members(group["group_id"])
        if not members:
            print("[!] This group has no members (this should not happen).")
            return

        print(f"\n--- Members of '{group['group_name']}' ---")
        headers = ["User ID", "Name", "Email", "Joined At"]
        rows = [
            [m["user_id"], m["name"], m["email"], str(m["joined_at"])[:16]]
            for m in members
        ]
        print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

    except Exception as exc:
        log.error("view_group_members() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not fetch members: {exc}")


def pick_group_for_feature(prompt: str = "Select a group") -> dict | None:
    """
    Public helper consumed by other modules (expenses, balances, trips,
    dashboard) — returns the chosen group dict or None.
    """
    session = require_session()
    return _pick_group(session["user_id"], prompt=prompt)