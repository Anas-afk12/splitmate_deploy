"""
expenses.py — Add expenses (auto-split equally) and list them.
ACID guarantee: every expense insert is wrapped in a MySQL transaction.
Any failure triggers a ROLLBACK and the error is logged with full context.
"""
import traceback
from decimal import Decimal
from tabulate import tabulate
import db_mysql as mysql
import db_mongo as mongo
from auth import require_session
from groups import pick_group_for_feature
from logger import get_logger

log = get_logger(__name__)


def add_expense() -> None:
    """
    Interactive flow to add a new expense to a group.
    Steps:
      1. User selects a group they belong to.
      2. System shows all members — user selects who paid.
      3. User enters description and total amount.
      4. System confirms the per-person split amount.
      5. ACID transaction: INSERT expense + INSERT splits → COMMIT or ROLLBACK.
    """
    session = require_session()
    print("\n--- Add Expense ---")
    try:
        group = pick_group_for_feature("Select group for expense")
        if not group:
            return

        group_id = group["group_id"]
        members = mysql.get_group_members(group_id)
        if not members:
            print("[!] This group has no members.")
            return

        # ── Who paid? ──────────────────────────────────────────────────
        print(f"\nMembers of '{group['group_name']}':")
        for i, m in enumerate(members, 1):
            marker = " (you)" if m["user_id"] == session["user_id"] else ""
            print(f"  {i}. {m['name']}{marker}")

        paid_choice = input("Who paid? Enter number: ").strip()
        if not paid_choice.isdigit() or not (1 <= int(paid_choice) <= len(members)):
            print(f"[!] Please enter a number between 1 and {len(members)}.")
            return

        payer   = members[int(paid_choice) - 1]
        paid_by = payer["user_id"]

        # ── Description ────────────────────────────────────────────────
        description = input("Description (e.g. Dinner): ").strip()
        if not description:
            print("[!] Description cannot be empty.")
            return

        # ── Amount ─────────────────────────────────────────────────────
        amount_raw = input("Total amount (PKR): ").strip()
        try:
            total_amount = Decimal(amount_raw)
            if total_amount <= 0:
                raise ValueError("Amount must be positive.")
        except Exception:
            print("[!] Invalid amount. Enter a positive number.")
            return

        member_ids = [m["user_id"] for m in members]
        n     = len(member_ids)
        share = round(total_amount / n, 2)
        splits = [(uid, share) for uid in member_ids]

        # ── Confirm ────────────────────────────────────────────────────
        print(f"\n  Expense    : {description}")
        print(f"  Total      : PKR {float(total_amount):,.2f}")
        print(f"  Paid by    : {payer['name']}")
        print(f"  Split among: {n} members (≈ PKR {float(share):,.2f} each)")
        confirm = input("Confirm? (y/n): ").strip().lower()
        if confirm != "y":
            print("Cancelled.")
            return

        # ── ACID Transaction ───────────────────────────────────────────
        # add_expense(group_id, description, amount, paid_by, splits)
        expense_id = mysql.add_expense(
            group_id=group_id,
            description=description,
            amount=total_amount,
            paid_by=paid_by,
            splits=splits,
        )
        print(
            f"\n[TRANSACTION] add_expense | user_id={session['user_id']} | "
            f"group_id={group_id} | COMMITTED ✓"
        )
        mongo.log_activity(
            user_id=session["user_id"],
            user_name=session["name"],
            action="added_expense",
            details=(
                f"Paid PKR {float(total_amount):,.2f} for {description} "
                f"in group {group['group_name']}"
            ),
        )
        print(f"[✓] Expense '{description}' added (ID: {expense_id}).")

    except Exception as exc:
        log.error("add_expense() failed: %s\n%s", exc, traceback.format_exc())
        print(f"\n[TRANSACTION] add_expense | ROLLED BACK ✗ | Error: {exc}")
        print(f"[!] Could not add expense: {exc}")


def list_expenses() -> None:
    """Display all expenses for a selected group in a table."""
    session = require_session()  # noqa: F841 — ensures login guard
    print("\n--- List Expenses ---")
    try:
        group = pick_group_for_feature("Select group to view expenses")
        if not group:
            return

        expenses = mysql.get_expenses_for_group(group["group_id"])
        if not expenses:
            print(f"No expenses found in '{group['group_name']}'.")
            return

        print(f"\nExpenses in '{group['group_name']}':")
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

        # Offer to drill down into a specific expense's splits.
        view_splits = input("\nView splits for an expense? Enter Expense ID (0 to skip): ").strip()
        if view_splits and view_splits != "0" and view_splits.isdigit():
            _show_splits(int(view_splits))

    except Exception as exc:
        log.error("list_expenses() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not fetch expenses: {exc}")


def _show_splits(expense_id: int) -> None:
    """Print the individual split breakdown for one expense."""
    splits = mysql.get_splits_for_expense(expense_id)
    if not splits:
        print("[!] No splits found for that expense ID.")
        return

    print(f"\nSplits for Expense #{expense_id}:")
    headers = ["Split ID", "Member", "Amount Owed (PKR)", "Settled?"]
    rows = [
        [
            s["split_id"],
            s["name"],
            f"{float(s['amount']):,.2f}",
            "Yes" if s["is_settled"] else "No",
        ]
        for s in splits
    ]
    print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))