"""
debt_simplifier.py — Minimum Cash Flow Algorithm for SplitMate.

Reduces N debt transactions to the minimum number of payments needed
to settle all debts in a group.

Example:
  A owes B PKR 500
  B owes C PKR 500
  → Simplified: A pays C PKR 500 directly (1 transaction instead of 2)

Algorithm: Greedy approach on net balances (O(n log n))
"""
from __future__ import annotations
from decimal import Decimal
import db_mysql as mysql


def _get_net_balances(group_id: int) -> dict[int, dict]:
    """Calculate net balance for each member using actual unsettled splits."""
    members = mysql.get_group_members(group_id)
    net = {}
    for m in members:
        uid = m["user_id"]
        # What this user owes others (unsettled splits where they are debtor)
        owes = mysql.get_unsettled_debts_for_user(uid, group_id)
        owes_total = sum(float(d["amount"]) for d in owes)
        # What others owe this user (unsettled splits where they are creditor)
        owed = mysql.get_amounts_owed_to_user(uid, group_id)
        owed_total = sum(float(d["amount"]) for d in owed)
        net_val = owed_total - owes_total
        net[uid] = {
            "user_id": uid,
            "name": m["name"],
            "net": round(net_val, 2),
        }
    return net


def simplify_debts(group_id: int) -> dict:
    """
    Run minimum cash flow algorithm on group debts.
    Returns optimized list of transactions.
    """
    net_balances = _get_net_balances(group_id)

    if not net_balances:
        return {"transactions": [], "original_count": 0, "simplified_count": 0, "savings": 0}

    # Get original debt count
    original_debts = mysql.get_group_debt_ledger(group_id)
    original_count = len(original_debts)

    # Build creditors (net > 0, owed money) and debtors (net < 0, owe money)
    creditors = []  # (amount, user_id, name)
    debtors   = []  # (amount, user_id, name)

    for uid, data in net_balances.items():
        n = round(data["net"], 2)
        if n > 0.01:
            creditors.append([n, uid, data["name"]])
        elif n < -0.01:
            debtors.append([-n, uid, data["name"]])  # store as positive

    # Sort descending for greedy
    creditors.sort(reverse=True)
    debtors.sort(reverse=True)

    transactions = []

    i, j = 0, 0
    while i < len(creditors) and j < len(debtors):
        credit_amt, credit_uid, credit_name = creditors[i]
        debt_amt,   debt_uid,   debt_name   = debtors[j]

        amount = round(min(credit_amt, debt_amt), 2)

        if amount > 0.01:
            transactions.append({
                "from_user_id":   debt_uid,
                "from_user_name": debt_name,
                "to_user_id":     credit_uid,
                "to_user_name":   credit_name,
                "amount":         amount,
            })

        creditors[i][0] = round(credit_amt - amount, 2)
        debtors[j][0]   = round(debt_amt   - amount, 2)

        if creditors[i][0] < 0.01:
            i += 1
        if debtors[j][0] < 0.01:
            j += 1

    simplified_count = len(transactions)
    savings = max(0, original_count - simplified_count)

    return {
        "transactions":     transactions,
        "original_count":   original_count,
        "simplified_count": simplified_count,
        "savings":          savings,
        "message": (
            f"Reduced {original_count} payments to {simplified_count} — saving {savings} transactions!"
            if savings > 0
            else "Already at minimum transactions." if simplified_count > 0
            else "All settled up!"
        ),
    }
