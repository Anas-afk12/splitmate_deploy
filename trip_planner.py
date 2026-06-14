"""
trip_planner.py — Smart trip planning engine.

Scores each member on willingness & affordability using group finances:
  • Availability & stated max budget
  • Unsettled debts (penalty)
  • Net balance in the group
  • Payment reliability (settlements vs open debts)
  • Group pool affordability & per-person cost estimates

No external AI API — fast, explainable, runs locally.
"""
from __future__ import annotations

from decimal import Decimal

import db_mysql as mysql


def _reliability_label(pct: float) -> str:
    if pct >= 80:
        return "Excellent payer"
    if pct >= 60:
        return "Good payer"
    if pct >= 40:
        return "Average"
    return "Has outstanding debts"


def _readiness_label(score: float) -> str:
    if score >= 80:
        return "Highly recommended"
    if score >= 60:
        return "Good to go"
    if score >= 40:
        return "Proceed with caution"
    return "Not recommended"


def _score_color(score: float) -> str:
    if score >= 75:
        return "green"
    if score >= 50:
        return "yellow"
    return "red"


def _trip_score_label(score: float) -> str:
    if score >= 75:
        return "Excellent"
    if score >= 55:
        return "Good"
    if score >= 35:
        return "Risky"
    return "Not recommended"


def _cost_breakdown(total: float) -> dict:
    """Typical group-trip budget split (PKR)."""
    if total <= 0:
        return {}
    return {
        "accommodation": round(total * 0.40, 2),
        "transport": round(total * 0.30, 2),
        "food": round(total * 0.20, 2),
        "activities": round(total * 0.10, 2),
    }


def generate_trip_plan(trip_id: int) -> dict:
    """Build a full trip plan with per-member scores and recommendations."""
    trip = mysql.get_trip_by_id(trip_id)
    if not trip:
        return {}

    group_id = trip["group_id"]
    destination = trip.get("destination", "the trip")
    trip_date = str(trip.get("trip_date", ""))
    trip_budget = float(trip["estimated_budget"]) if trip.get("estimated_budget") else None
    group_members = mysql.get_group_members(group_id)
    trip_members = {m["user_id"]: m for m in mysql.get_trip_members(trip_id)}
    total_group_expenses = float(mysql.get_total_group_expenses(group_id))
    group_size = len(group_members)

    member_plans = []
    total_unsettled = 0.0

    for gm in group_members:
        uid = gm["user_id"]
        tm = trip_members.get(uid, {})
        bal = mysql.get_balance_for_user_in_group(uid, group_id)
        you_owe = float(mysql.get_total_user_owes(uid, group_id))
        owed_to_you = float(mysql.get_total_owed_to_user(uid, group_id))
        stats = mysql.get_user_payment_stats(uid, group_id)
        total_unsettled += you_owe

        is_available = bool(tm.get("is_available", False)) if tm else False
        max_budget = float(tm["max_budget"]) if tm.get("max_budget") is not None else None
        net = float(bal["net"])
        paid = float(bal["paid"])
        owed_share = float(bal["owed"])

        settled = stats["settlements_made"]
        open_debts = stats["unsettled_debts"]
        reliability = (settled / (settled + open_debts)) * 100 if (settled + open_debts) else 100.0

        score = 0.0
        reasons: list[str] = []

        if is_available:
            score += 28
            reasons.append("Marked available for the trip")
        else:
            reasons.append("Not available or hasn't responded yet")

        if max_budget is not None and max_budget > 0:
            if trip_budget:
                budget_fit = min(max_budget / trip_budget, 1.0)
                score += 27 * budget_fit
                if budget_fit >= 1:
                    reasons.append(f"Budget PKR {max_budget:,.0f} fully covers trip estimate")
                elif budget_fit >= 0.75:
                    reasons.append(
                        f"Budget PKR {max_budget:,.0f} covers {budget_fit * 100:.0f}% of estimate"
                    )
                else:
                    reasons.append(
                        f"Budget PKR {max_budget:,.0f} is below trip estimate PKR {trip_budget:,.0f}"
                    )
            else:
                score += 20
                reasons.append(f"Stated max budget PKR {max_budget:,.0f}")
        else:
            reasons.append("No budget set — ask them to submit max budget")

        if you_owe > 0:
            debt_ratio = you_owe / max(max_budget or trip_budget or you_owe or 1, 1)
            penalty = min(40, debt_ratio * 40)
            score -= penalty
            reasons.append(f"Owes PKR {you_owe:,.0f} unsettled in this group")
        else:
            score += 12
            reasons.append("No unsettled debts in group")

        if net > 0:
            bonus = min(12, net / 800)
            score += bonus
            reasons.append(f"Net +PKR {net:,.0f} (others owe them)")
        elif net < -500:
            score -= min(12, abs(net) / 800)
            reasons.append(f"Net -PKR {abs(net):,.0f} in group")

        score += reliability * 0.18
        reasons.append(f"Payment reliability {reliability:.0f}% — {_reliability_label(reliability)}")

        if paid > 0 and group_size > 1:
            contribution_pct = (paid / max(total_group_expenses, 1)) * 100
            if contribution_pct >= 25:
                score += 5
                reasons.append(f"Active contributor ({contribution_pct:.0f}% of group spending)")

        score = round(max(0, min(100, score)), 1)

        effective = max(0.0, (max_budget or 0) - you_owe * 0.6)
        if owed_to_you > 0:
            effective += owed_to_you * 0.35

        member_plans.append({
            "user_id": uid,
            "name": gm["name"],
            "is_available": is_available,
            "max_budget": max_budget,
            "net_balance": net,
            "paid": paid,
            "owed_share": owed_share,
            "you_owe": you_owe,
            "owed_to_you": owed_to_you,
            "reliability_pct": round(reliability, 1),
            "readiness_score": score,
            "readiness_label": _readiness_label(score),
            "score_color": _score_color(score),
            "effective_contribution": round(effective, 2),
            "reasons": reasons,
        })

    member_plans.sort(key=lambda x: x["readiness_score"], reverse=True)

    available = [m for m in member_plans if m["is_available"]]
    recommended_going = [m for m in member_plans if m["is_available"] and m["readiness_score"] >= 50]
    going_count = len(recommended_going)
    budgets = [m["effective_contribution"] for m in recommended_going if m["effective_contribution"] > 0]
    group_pool = round(sum(budgets), 2)
    recommended_per_person = min(budgets) if budgets else None

    per_person_estimate = None
    if trip_budget and going_count > 0:
        per_person_estimate = round(trip_budget / going_count, 2)
    elif trip_budget and available:
        per_person_estimate = round(trip_budget / len(available), 2)

    affordability_pct = None
    if trip_budget and group_pool > 0:
        affordability_pct = round(min((group_pool / trip_budget) * 100, 999), 1)

    feasible = False
    if trip_budget is None:
        feasible = going_count >= 2
    elif recommended_per_person and recommended_per_person >= trip_budget * 0.85:
        feasible = True
    elif group_pool >= trip_budget * 0.9 and going_count >= 2:
        feasible = True

    settle_first = sorted(
        [m for m in member_plans if m["you_owe"] > 500],
        key=lambda x: x["you_owe"],
        reverse=True,
    )[:3]

    action_items: list[str] = []
    if not available:
        action_items.append("No one has marked availability — poll the group first.")
    elif len([m for m in available if m["max_budget"]]) < len(available):
        action_items.append("Some available members haven't set a budget — collect max budgets.")
    if settle_first:
        names = ", ".join(m["name"] for m in settle_first)
        action_items.append(f"Settle debts before booking: {names}.")
    if trip_budget and per_person_estimate and recommended_per_person:
        if per_person_estimate > recommended_per_person:
            action_items.append(
                f"Per-person cost (~PKR {per_person_estimate:,.0f}) exceeds "
                f"weakest willing member (PKR {recommended_per_person:,.0f}). "
                "Trim activities or invite more payers."
            )
    if going_count < 2 and available:
        action_items.append("Need at least 2 members with readiness score ≥ 50 to split costs fairly.")

    trip_score = 0.0
    if available:
        trip_score += min(30, len(available) / max(group_size, 1) * 30)
    if recommended_going:
        avg_readiness = sum(m["readiness_score"] for m in recommended_going) / len(recommended_going)
        trip_score += avg_readiness * 0.35
    if affordability_pct is not None:
        trip_score += min(25, affordability_pct * 0.25)
    elif trip_budget is None:
        trip_score += 10
    if total_unsettled == 0:
        trip_score += 10
    else:
        trip_score -= min(20, total_unsettled / max(trip_budget or total_unsettled, 1) * 20)
    trip_score = round(max(0, min(100, trip_score)), 1)

    if not available:
        verdict = "Trip planning blocked — no availability responses yet."
        suggestion = (
            f"Ask all {group_size} members to open the trip and set availability "
            f"and max budget for {destination} ({trip_date})."
        )
    elif going_count < 2:
        verdict = "Not enough ready members for a group trip."
        suggestion = (
            "Only "
            + str(going_count)
            + " member(s) scored ≥ 50/100. Others should settle debts, raise budgets, "
            "or confirm availability."
        )
    elif trip_budget and affordability_pct is not None and affordability_pct < 70:
        verdict = f"Trip may be over budget — group can cover ~{affordability_pct:.0f}% of estimate."
        suggestion = (
            f"Group pool PKR {group_pool:,.0f} vs estimate PKR {trip_budget:,.0f}. "
            f"Target PKR {recommended_per_person:,.0f}/person or pick a cheaper plan."
        )
    elif trip_budget and per_person_estimate and recommended_per_person and per_person_estimate > recommended_per_person * 1.15:
        verdict = "Per-person cost is tight for the current group."
        suggestion = (
            f"Estimated PKR {per_person_estimate:,.0f}/person for {going_count} going; "
            f"lowest comfortable budget is PKR {recommended_per_person:,.0f}. "
            "Reduce estimate or add more members."
        )
    elif feasible:
        verdict = f"Trip to {destination} looks feasible — score {trip_score:.0f}/100."
        top = ", ".join(m["name"] for m in recommended_going[:4])
        suggestion = (
            f"Plan for ~PKR {per_person_estimate or recommended_per_person:,.0f} per person "
            f"({going_count} recommended). Core group: {top}."
        )
    else:
        verdict = "More budget info needed before confirming this trip."
        suggestion = "Have every member set availability and a realistic max budget."

    budget_tiers = {}
    if trip_budget:
        budget_tiers = {
            "budget": round(trip_budget * 0.75, 2),
            "standard": trip_budget,
            "premium": round(trip_budget * 1.25, 2),
        }

    return {
        "trip": trip,
        "group_id": group_id,
        "total_group_expenses": total_group_expenses,
        "trip_budget": trip_budget,
        "recommended_budget": recommended_per_person,
        "per_person_estimate": per_person_estimate,
        "group_pool": group_pool,
        "affordability_pct": affordability_pct,
        "trip_score": trip_score,
        "trip_score_label": _trip_score_label(trip_score),
        "feasible": feasible,
        "verdict": verdict,
        "suggestion": suggestion,
        "action_items": action_items,
        "cost_breakdown": _cost_breakdown(trip_budget) if trip_budget else {},
        "budget_tiers": budget_tiers,
        "settle_first": [
            {"name": m["name"], "you_owe": m["you_owe"]} for m in settle_first
        ],
        "recommended_going": [m["name"] for m in recommended_going],
        "members": member_plans,
        "available_count": sum(1 for m in member_plans if m["is_available"]),
        "going_count": going_count,
    }
