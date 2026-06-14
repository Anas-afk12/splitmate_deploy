"""
balances.py — Net balance calculation and debt settlement.
Balance logic:
  net = total_paid_by_user − total_owed_by_user
  net > 0  → others owe you
  net < 0  → you owe others
  net = 0  → you are even
Settle-debt ACID transaction:
  BEGIN → UPDATE expense_splits SET is_settled=TRUE → INSERT settlements → COMMIT
  Any failure → ROLLBACK → log error → show clean message to user.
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


def view_balances() -> None:
    """Show net balance summary for the logged-in user in a chosen group."""
    session = require_session()
    print("\n--- My Balance ---")
    try:
        group = pick_group_for_feature("Select group to view balance")
        if not group:
            return

        group_id = group["group_id"]
        user_id  = session["user_id"]
        currency = _get_currency(user_id)

        # get_balance_for_user_in_group returns {paid, owed, net}
        balance = mysql.get_balance_for_user_in_group(user_id, group_id)
        net     = balance["net"]

        print(f"\n  Group        : {group['group_name']}")
        print(f"  Total paid   : {currency} {float(balance['paid']):,.2f}")
        print(f"  Total owed   : {currency} {float(balance['owed']):,.2f}")
        print(f"  Net balance  : {currency} {float(net):,.2f}")

        if net > 0:
            print(f"\n  ✅ You are owed {currency} {float(net):,.2f} by the group.")
        elif net < 0:
            print(f"\n  ⚠️  You owe {currency} {float(abs(net)):,.2f} to the group.")
        else:
            print("\n  ✅ You are perfectly even with the group!")

        # ── Per-person breakdown of who owes you ──────────────────────
        # get_amounts_owed_to_user → keys: split_id, debtor_id, debtor_name, amount, description
        owed_to_me = mysql.get_amounts_owed_to_user(user_id, group_id)
        if owed_to_me:
            print(f"\n  People who owe you:")
            headers = ["Split ID", "Debtor", "Expense", "Amount (PKR)", "Settled?"]
            rows = [
                [r["split_id"], r["debtor_name"], r["description"],
                 f"{float(r['amount']):,.2f}", "No"]
                for r in owed_to_me
            ]
            print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

        # ── Per-person breakdown of what you owe ──────────────────────
        # get_unsettled_debts_for_user → keys: split_id, expense_id, description, amount, creditor_id, creditor_name
        i_owe = mysql.get_unsettled_debts_for_user(user_id, group_id)
        if i_owe:
            print(f"\n  You owe:")
            headers = ["Split ID", "Creditor", "Expense", "Amount (PKR)", "Settled?"]
            rows = [
                [r["split_id"], r["creditor_name"], r["description"],
                 f"{float(r['amount']):,.2f}", "No"]
                for r in i_owe
            ]
            print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

    except Exception as exc:
        log.error("view_balances() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Could not fetch balances: {exc}")


def settle_debt() -> None:
    """
    Let the logged-in user settle one of their unsettled debts.
    ACID transaction:
      UPDATE expense_splits SET is_settled=TRUE
      INSERT into settlements
      COMMIT / ROLLBACK
    """
    session = require_session()
    print("\n--- Settle a Debt ---")
    try:
        group = pick_group_for_feature("Select group to settle debt in")
        if not group:
            return

        group_id = group["group_id"]
        user_id  = session["user_id"]

        # get_unsettled_debts_for_user → keys: split_id, expense_id, description, amount, creditor_id, creditor_name
        debts = mysql.get_unsettled_debts_for_user(user_id, group_id)
        if not debts:
            print("[✓] You have no outstanding debts in this group!")
            return

        print(f"\nYour unsettled debts in '{group['group_name']}':")
        headers = ["#", "Split ID", "You owe", "Amount (PKR)", "For"]
        rows = [
            [i + 1, d["split_id"], d["creditor_name"],
             f"{float(d['amount']):,.2f}", d["description"]]
            for i, d in enumerate(debts)
        ]
        print(tabulate(rows, headers=headers, tablefmt="rounded_outline"))

        choice = input("Choose debt to settle (number): ").strip()
        if not choice.isdigit() or not (1 <= int(choice) <= len(debts)):
            print(f"[!] Please enter a number between 1 and {len(debts)}.")
            return

        debt = debts[int(choice) - 1]
        print(
            f"\n  You are about to settle {float(debt['amount']):,.2f} PKR "
            f"with {debt['creditor_name']} for '{debt['description']}'."
        )
        confirm = input("Confirm? (y/n): ").strip().lower()
        if confirm != "y":
            print("Cancelled.")
            return

        # ── ACID transaction ──────────────────────────────────────────
        # settle_split(user_id, group_id, split_ids, total_amount, paid_to)
        mysql.settle_split(
            user_id=user_id,
            group_id=group_id,
            split_ids=[debt["split_id"]],
            total_amount=Decimal(str(debt["amount"])),
            paid_to=debt["creditor_id"],
        )
        print(
            f"\n[TRANSACTION] settle_debt | user_id={user_id} | "
            f"split_id={debt['split_id']} | COMMITTED ✓"
        )
        mongo.log_activity(
            user_id=session["user_id"],
            user_name=session["name"],
            action="settled_debt",
            details=(
                f"Settled PKR {float(debt['amount']):,.2f} "
                f"with {debt['creditor_name']} for '{debt['description']}'"
            ),
        )
        print(f"[✓] Debt settled successfully!")

    except Exception as exc:
        log.error("settle_debt() failed: %s\n%s", exc, traceback.format_exc())
        print(
            f"\n[TRANSACTION] settle_debt | user_id={session['user_id']} | "
            f"ROLLED BACK ✗ | Error: {exc}"
        )
        print(f"[!] Could not settle debt: {exc}")


# ------------------------------------------------------------------
# Internal helper
# ------------------------------------------------------------------

def _get_currency(user_id: int) -> str:
    """Fetch the user's preferred currency from MongoDB (default: PKR)."""
    try:
        prefs = mongo.get_preferences(user_id)
        return prefs.get("preferred_currency", "PKR")
    except Exception:
        return "PKR"