"""
ai_insights.py — LLM-powered financial insights for SplitMate groups.

Pulls real data from MySQL/MongoDB, sends it to Claude API,
and returns natural-language analysis covering:
  • Spending patterns & category breakdown
  • Debt warnings & who should settle first
  • Member behaviour & payment reliability
  • Trip feasibility recommendation
  • Actionable next steps
"""
from __future__ import annotations
import json
from decimal import Decimal
from datetime import date, datetime

import requests

import db_mysql as mysql
import db_mongo as mongo
from logger import get_logger

log = get_logger(__name__)

GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODEL   = "llama-3.3-70b-versatile"


# ── serialisation helper ─────────────────────────────────────────────
def _safe(obj):
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return str(obj)
    return obj


def _clean(d: dict) -> dict:
    if not isinstance(d, dict):
        return d
    return {k: _safe(v) for k, v in d.items()}


def _clean_list(lst: list[dict]) -> list[dict]:
    if not lst:
        return []
    return [_clean(r) for r in lst]


def _deep_clean(obj):
    """Recursively clean any nested structure."""
    from decimal import Decimal
    from datetime import date, datetime
    if isinstance(obj, dict):
        return {k: _deep_clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_deep_clean(i) for i in obj]
    if isinstance(obj, Decimal):
        return float(obj)
    if isinstance(obj, (date, datetime)):
        return str(obj)
    return obj


# ── data collector ───────────────────────────────────────────────────

def _collect_group_context(group_id: int, user_id: int) -> dict:
    """Pull all relevant data for a group into a single context dict."""
    group        = mysql.get_group_by_id(group_id)
    members      = mysql.get_group_members(group_id)
    expenses     = mysql.get_expenses_for_group(group_id)
    settlements  = mysql.get_settlements_for_group(group_id)
    member_bals  = mysql.get_group_member_balances(group_id)
    trips        = mysql.get_trips_for_group(group_id)
    activity     = mongo.get_all_activity_for_group_members(
                       [m["user_id"] for m in members], limit=20)

    # Per-member detail
    member_details = []
    for m in members:
        uid   = m["user_id"]
        bal   = mysql.get_balance_for_user_in_group(uid, group_id)
        debts = mysql.get_unsettled_debts_for_user(uid, group_id)
        stats = mysql.get_user_payment_stats(uid, group_id)
        member_details.append({
            "user_id":          uid,
            "name":             m["name"],
            "paid":             _safe(bal["paid"]),
            "owed_share":       _safe(bal["owed"]),
            "net_balance":      _safe(bal["net"]),
            "unsettled_debts":  _clean_list(debts),
            "settlements_made": stats["settlements_made"],
            "open_debt_count":  stats["unsettled_debts"],
            "reliability_pct":  round(
                stats["settlements_made"] /
                max(stats["settlements_made"] + stats["unsettled_debts"], 1) * 100, 1
            ),
        })

    # Trip context (most recent trip if any)
    trip_context = None
    if trips:
        t = trips[0]
        tid = t["trip_id"]
        try:
            from trip_planner import generate_trip_plan
            plan = generate_trip_plan(tid)
            trip_context = {
                "destination":       t.get("destination"),
                "trip_date":         str(t.get("trip_date", "")),
                "estimated_budget":  _safe(t.get("estimated_budget")),
                "trip_score":        plan.get("trip_score"),
                "trip_score_label":  plan.get("trip_score_label"),
                "feasible":          plan.get("feasible"),
                "verdict":           plan.get("verdict"),
                "action_items":      plan.get("action_items", []),
                "going_count":       plan.get("going_count"),
                "per_person_estimate": _safe(plan.get("per_person_estimate")),
            }
        except Exception as exc:
            log.warning("trip_planner failed for trip %s: %s", tid, exc)
            trip_context = {"destination": t.get("destination"),
                            "estimated_budget": _safe(t.get("estimated_budget"))}

    # Activity summary
    action_counts: dict[str, int] = {}
    for entry in activity:
        a = entry.get("action", "other")
        action_counts[a] = action_counts.get(a, 0) + 1

    return {
        "group":          _clean(group) if group else {},
        "members":        member_details,
        "expenses":       _clean_list(expenses[:20]),   # last 20
        "total_expenses": sum(float(_safe(e.get("amount", 0))) for e in expenses),
        "settlements":    _clean_list(settlements[:10]),
        "member_balances": _clean_list(member_bals),
        "trip":           trip_context,
        "recent_activity_summary": action_counts,
        "currency":       "PKR",
    }


# ── prompt builder ───────────────────────────────────────────────────

def _build_prompt(ctx: dict, requesting_user_name: str) -> str:
    member_count = max(len(ctx.get("members", [])), 1)
    total_expenses = ctx.get("total_expenses", 0)
    per_person = round(total_expenses / member_count, 0)
    trip = ctx.get("trip")

    pakistan_trips = """
PAKISTANI TRIP COST ESTIMATES:
- Murree: PKR 8,000-15,000/person (2 days)
- Naran/Kaghan: PKR 20,000-35,000/person (3-4 days)
- Swat Valley: PKR 15,000-25,000/person (3 days)
- Neelum Valley: PKR 18,000-30,000/person (3-4 days)
- Hunza/Gilgit: PKR 35,000-60,000/person (5-7 days)
- Skardu: PKR 40,000-70,000/person (5-7 days)
- Fairy Meadows: PKR 45,000-80,000/person (4-5 days)
- Lahore city trip: PKR 5,000-10,000/person (1-2 days)
- Ratti Gali Lake: PKR 15,000-22,000/person (2-3 days)
- Khunjerab Pass: PKR 50,000-75,000/person (6-7 days)
"""

    trip_section = "Also analyse the planned trip and give GO/CAUTION/NO-GO verdict." if trip else "Suggest 2-3 specific Pakistani destinations with real cost estimates."

    prompt = f"""You are SplitMate AI, a smart financial assistant for group expense splitting in Pakistan.
Analyse the group data and provide insights for {requesting_user_name}.

GROUP DATA:
{json.dumps(_deep_clean(ctx), indent=2)}

{pakistan_trips}

Write your response in these sections:

## 💸 Spending Overview
Total spending, average per person, patterns.

## ⚠️ Debt Alerts
Who owes whom. Flag poor payment reliability under 60 percent.

## 🏆 Member Behaviour
Rank by contribution. Call out top contributors and non-payers.

## ✈️ Trip Suggestions
Group has {member_count} members with roughly PKR {per_person:,.0f} per person available.
Based on this budget, recommend specific Pakistani destinations from the reference data.
{trip_section}

## ✅ Action Items
3-5 specific next steps in priority order.

Be friendly but direct. Use PKR. Max 500 words."""
    return prompt


def generate_group_insights(group_id: int, user_id: int, user_name: str) -> dict:
    """
    Generate AI-powered insights for a group.
    Returns dict with keys: insights (str), context_summary (dict), ok (bool).
    """
    try:
        ctx = _collect_group_context(group_id, user_id)
    except Exception as exc:
        log.error("Failed to collect group context: %s", exc)
        return {"ok": False, "error": f"Could not load group data: {exc}"}

    prompt = _build_prompt(ctx, user_name)

    try:
        import os
        api_key = os.getenv("GROQ_API_KEY", "")
        if not api_key:
            return {"ok": False, "error": "GROQ_API_KEY not configured in .env"}
        resp = requests.post(
            GROQ_API_URL,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {api_key}",
            },
            json={
                "model":      GROQ_MODEL,
                "max_tokens": 1000,
                "messages":   [{"role": "user", "content": prompt}],
            },
            timeout=30,
        )
        resp.raise_for_status()
        data = resp.json()
        insights = data["choices"][0]["message"]["content"].strip()
    except requests.exceptions.Timeout:
        return {"ok": False, "error": "AI service timed out. Try again in a moment."}
    except requests.exceptions.RequestException as exc:
        log.error("Claude API request failed: %s", exc)
        return {"ok": False, "error": f"AI service unavailable: {exc}"}

    # Brief summary for the response envelope
    context_summary = {
        "group_name":    ctx["group"].get("name"),
        "member_count":  len(ctx["members"]),
        "total_expenses": ctx["total_expenses"],
        "currency":      ctx["currency"],
        "has_trip":      ctx["trip"] is not None,
    }

    return {
        "ok":              True,
        "insights":        insights,
        "context_summary": context_summary,
    }