"""
trip_planner.py — Smart trip planning engine v2.

Scores each member on 6 weighted dimensions:
  1. Availability (25pts)         — Did they confirm they're coming?
  2. Budget fit (25pts)           — Can they afford the trip estimate?
  3. Debt status (20pts)          — Do they have unsettled debts?
  4. Contribution rank (15pts)    — How much do they pay vs others?
  5. Payment reliability (10pts)  — Do they settle debts promptly?
  6. Net balance bonus (5pts)     — Are others in debt to them?
"""
from __future__ import annotations
from decimal import Decimal
import db_mysql as mysql


def _reliability_label(pct: float) -> str:
    if pct >= 90: return "Excellent payer"
    if pct >= 70: return "Good payer"
    if pct >= 50: return "Average payer"
    if pct >= 30: return "Slow payer"
    return "Poor payment history"


def _readiness_label(score: float) -> str:
    if score >= 85: return "Highly recommended"
    if score >= 70: return "Good to go"
    if score >= 55: return "Proceed with caution"
    if score >= 40: return "Needs attention"
    return "Not recommended"


def _score_color(score: float) -> str:
    if score >= 75: return "green"
    if score >= 50: return "yellow"
    return "red"


def _trip_score_label(score: float) -> str:
    if score >= 80: return "Excellent"
    if score >= 60: return "Good"
    if score >= 40: return "Risky"
    return "Not recommended"


def _contribution_label(rank: int, total: int, pct: float) -> str:
    if total <= 1: return f"Solo payer ({pct:.0f}% of group expenses)"
    if rank == 1: return f"Top contributor ({pct:.0f}% of group expenses)"
    if rank == 2 and total >= 3: return f"2nd highest contributor ({pct:.0f}%)"
    if pct >= (100 / total) * 1.2: return f"Above-average contributor ({pct:.0f}%)"
    if pct >= (100 / total) * 0.8: return f"Fair contributor ({pct:.0f}% of group expenses)"
    if pct > 0: return f"Low contributor ({pct:.0f}% of group expenses)"
    return "Has not paid any group expenses yet"


def _cost_breakdown(total: float) -> dict:
    if total <= 0: return {}
    return {
        "accommodation": round(total * 0.40, 2),
        "transport":     round(total * 0.30, 2),
        "food":          round(total * 0.20, 2),
        "activities":    round(total * 0.10, 2),
    }


def generate_trip_plan(trip_id: int) -> dict:
    trip = mysql.get_trip_by_id(trip_id)
    if not trip:
        return {}

    group_id       = trip["group_id"]
    destination    = trip.get("destination", "the trip")
    trip_date      = str(trip.get("trip_date", ""))
    trip_budget    = float(trip["estimated_budget"]) if trip.get("estimated_budget") else None
    group_members  = mysql.get_group_members(group_id)
    trip_members   = {m["user_id"]: m for m in mysql.get_trip_members(trip_id)}
    total_group_expenses = float(mysql.get_total_group_expenses(group_id))
    group_size     = len(group_members)

    # ── Pass 1: collect raw data for all members ──────────────────────
    raw = []
    for gm in group_members:
        uid  = gm["user_id"]
        tm   = trip_members.get(uid, {})
        bal  = mysql.get_balance_for_user_in_group(uid, group_id)
        stats = mysql.get_user_payment_stats(uid, group_id)
        raw.append({
            "uid":          uid,
            "name":         gm["name"],
            "tm":           tm,
            "bal":          bal,
            "you_owe":      float(mysql.get_total_user_owes(uid, group_id)),
            "owed_to_you":  float(mysql.get_total_owed_to_user(uid, group_id)),
            "stats":        stats,
            "is_available": bool(tm.get("is_available", False)) if tm else False,
            "max_budget":   float(tm["max_budget"]) if tm.get("max_budget") is not None else None,
            "paid":         float(bal["paid"]),
            "net":          float(bal["net"]),
            "owed_share":   float(bal["owed"]),
        })

    # Contribution ranking (sorted by paid desc)
    sorted_by_paid = sorted(raw, key=lambda x: x["paid"], reverse=True)
    contribution_ranks = {r["uid"]: i + 1 for i, r in enumerate(sorted_by_paid)}

    total_unsettled = sum(r["you_owe"] for r in raw)
    member_plans = []

    # ── Pass 2: score each member ─────────────────────────────────────
    for r in raw:
        uid          = r["uid"]
        you_owe      = r["you_owe"]
        owed_to_you  = r["owed_to_you"]
        paid         = r["paid"]
        net          = r["net"]
        max_budget   = r["max_budget"]
        is_available = r["is_available"]
        settled      = r["stats"]["settlements_made"]
        open_debts   = r["stats"]["unsettled_debts"]
        rank         = contribution_ranks[uid]

        score   = 0.0
        reasons = []

        # ── 1. AVAILABILITY (0–25 pts) ────────────────────────────────
        if is_available:
            score += 25
            reasons.append("Marked available for the trip")
        else:
            score += 0
            reasons.append("Not available or hasn't responded yet")

        # ── 2. BUDGET FIT (0–25 pts) ──────────────────────────────────
        if max_budget is not None and max_budget > 0:
            if trip_budget:
                budget_fit = min(max_budget / trip_budget, 1.0)
                pts = round(25 * budget_fit, 1)
                score += pts
                if budget_fit >= 1.0:
                    reasons.append(f"Budget PKR {max_budget:,.0f} fully covers trip estimate")
                elif budget_fit >= 0.8:
                    reasons.append(f"Budget PKR {max_budget:,.0f} covers {budget_fit*100:.0f}% of estimate")
                elif budget_fit >= 0.6:
                    reasons.append(f"Budget PKR {max_budget:,.0f} covers {budget_fit*100:.0f}% — may need adjustment")
                else:
                    reasons.append(f"Budget PKR {max_budget:,.0f} is well below trip estimate PKR {trip_budget:,.0f}")
            else:
                score += 18
                reasons.append(f"Stated max budget PKR {max_budget:,.0f}")
        else:
            score += 0
            reasons.append("No budget set — ask them to submit max budget")

        # ── 3. DEBT STATUS (0–20 pts, penalty possible) ───────────────
        if you_owe <= 0:
            score += 20
            reasons.append("No unsettled debts in group")
        else:
            debt_ratio = you_owe / max(max_budget or trip_budget or you_owe, 1)
            penalty = min(20, debt_ratio * 20)
            score -= penalty
            severity = "large" if debt_ratio > 0.5 else "moderate" if debt_ratio > 0.2 else "small"
            reasons.append(f"Has {severity} unsettled debt of PKR {you_owe:,.0f}")

        # ── 4. CONTRIBUTION RANK (0–15 pts) ───────────────────────────
        if total_group_expenses > 0:
            contribution_pct = (paid / total_group_expenses) * 100
            fair_share_pct   = 100 / group_size if group_size > 0 else 100
            ratio            = contribution_pct / fair_share_pct if fair_share_pct > 0 else 0

            if ratio >= 1.5:
                pts = 15
            elif ratio >= 1.1:
                pts = 12
            elif ratio >= 0.9:
                pts = 9
            elif ratio >= 0.5:
                pts = 5
            elif ratio > 0:
                pts = 2
            else:
                pts = 0

            score += pts
            reasons.append(_contribution_label(rank, group_size, contribution_pct))
        else:
            score += 8  # neutral when no expenses yet
            reasons.append("No group expenses recorded yet")

        # ── 5. PAYMENT RELIABILITY (0–10 pts) ────────────────────────
        reliability = (settled / (settled + open_debts)) * 100 if (settled + open_debts) else 100.0
        rel_pts = round(reliability * 0.10, 1)
        score  += rel_pts
        reasons.append(f"Payment reliability {reliability:.0f}% — {_reliability_label(reliability)}")

        # ── 6. NET BALANCE BONUS (−5 to +5 pts) ──────────────────────
        if net > 0:
            bonus = min(5, net / 1000 * 5)
            score += bonus
            reasons.append(f"Net +PKR {net:,.0f} — others owe them money")
        elif net < -1000:
            penalty = min(5, abs(net) / 1000 * 5)
            score  -= penalty
            reasons.append(f"Net −PKR {abs(net):,.0f} — carries group debt")

        score = round(max(0, min(100, score)), 1)

        effective = max(0.0, (max_budget or 0) - you_owe * 0.5)
        if owed_to_you > 0:
            effective += owed_to_you * 0.4

        member_plans.append({
            "user_id":               uid,
            "name":                  r["name"],
            "is_available":          is_available,
            "max_budget":            max_budget,
            "net_balance":           net,
            "paid":                  paid,
            "owed_share":            r["owed_share"],
            "you_owe":               you_owe,
            "owed_to_you":           owed_to_you,
            "reliability_pct":       round(reliability, 1),
            "contribution_rank":     rank,
            "readiness_score":       score,
            "readiness_label":       _readiness_label(score),
            "score_color":           _score_color(score),
            "effective_contribution": round(effective, 2),
            "reasons":               reasons,
        })

    member_plans.sort(key=lambda x: x["readiness_score"], reverse=True)

    available         = [m for m in member_plans if m["is_available"]]
    recommended_going = [m for m in member_plans if m["is_available"] and m["readiness_score"] >= 50]
    going_count       = len(recommended_going)
    budgets           = [m["effective_contribution"] for m in recommended_going if m["effective_contribution"] > 0]
    group_pool        = round(sum(budgets), 2)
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
        [m for m in member_plans if m["you_owe"] > 200],
        key=lambda x: x["you_owe"], reverse=True,
    )[:3]

    action_items: list[str] = []
    if not available:
        action_items.append("No one has marked availability — poll the group first.")
    elif len([m for m in available if m["max_budget"]]) < len(available):
        missing = [m["name"] for m in available if not m["max_budget"]]
        action_items.append(f"Missing budgets from: {', '.join(missing)}. Collect before planning.")
    if settle_first:
        names = ", ".join(f"{m['name']} (PKR {m['you_owe']:,.0f})" for m in settle_first)
        action_items.append(f"Clear debts before booking: {names}.")
    if trip_budget and per_person_estimate and recommended_per_person:
        if per_person_estimate > recommended_per_person * 1.1:
            action_items.append(
                f"Per-person cost PKR {per_person_estimate:,.0f} exceeds weakest member's budget "
                f"PKR {recommended_per_person:,.0f}. Consider reducing trip budget or adding members."
            )
    low_contributors = [m for m in available if m["contribution_rank"] == group_size and m["paid"] == 0]
    if low_contributors:
        names = ", ".join(m["name"] for m in low_contributors)
        action_items.append(f"{names} haven't paid any group expenses — factor this into trip planning.")
    if going_count < 2 and available:
        action_items.append("Need at least 2 members with readiness ≥ 50 to split costs fairly.")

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
        verdict    = "Trip planning blocked — no availability responses yet."
        suggestion = f"Ask all {group_size} members to set availability and max budget for {destination} ({trip_date})."
    elif going_count < 2:
        verdict    = "Not enough ready members for a group trip."
        suggestion = f"Only {going_count} member(s) scored ≥ 50/100. Others should settle debts, raise budgets, or confirm availability."
    elif trip_budget and affordability_pct is not None and affordability_pct < 70:
        verdict    = f"Trip may be over budget — group can cover ~{affordability_pct:.0f}% of estimate."
        suggestion = f"Group pool PKR {group_pool:,.0f} vs estimate PKR {trip_budget:,.0f}. Target PKR {recommended_per_person:,.0f}/person or choose a cheaper destination."
    elif trip_budget and per_person_estimate and recommended_per_person and per_person_estimate > recommended_per_person * 1.15:
        verdict    = "Per-person cost is tight for the current group."
        suggestion = f"Estimated PKR {per_person_estimate:,.0f}/person for {going_count} going; lowest comfortable budget is PKR {recommended_per_person:,.0f}. Reduce estimate or invite more members."
    elif feasible:
        top        = ", ".join(m["name"] for m in recommended_going[:4])
        verdict    = f"Trip to {destination} looks feasible — score {trip_score:.0f}/100."
        suggestion = f"Plan for ~PKR {per_person_estimate or recommended_per_person:,.0f} per person ({going_count} recommended). Core group: {top}."
    else:
        verdict    = "More budget info needed before confirming this trip."
        suggestion = "Have every member set availability and a realistic max budget."

    budget_tiers = {}
    if trip_budget:
        budget_tiers = {
            "budget":   round(trip_budget * 0.75, 2),
            "standard": trip_budget,
            "premium":  round(trip_budget * 1.25, 2),
        }

    return {
        "trip":                 trip,
        "group_id":             group_id,
        "total_group_expenses": total_group_expenses,
        "trip_budget":          trip_budget,
        "recommended_budget":   recommended_per_person,
        "per_person_estimate":  per_person_estimate,
        "group_pool":           group_pool,
        "affordability_pct":    affordability_pct,
        "trip_score":           trip_score,
        "trip_score_label":     _trip_score_label(trip_score),
        "feasible":             feasible,
        "verdict":              verdict,
        "suggestion":           suggestion,
        "action_items":         action_items,
        "cost_breakdown":       _cost_breakdown(trip_budget) if trip_budget else {},
        "budget_tiers":         budget_tiers,
        "settle_first":         [{"name": m["name"], "you_owe": m["you_owe"]} for m in settle_first],
        "recommended_going":    [m["name"] for m in recommended_going],
        "members":              member_plans,
        "available_count":      sum(1 for m in member_plans if m["is_available"]),
        "going_count":          going_count,
    }
