"""
db_mongo.py — MongoDB connection and helper functions.

Collections used:
  splitmate_logs.activity_logs      — one document per user action
  splitmate_logs.user_preferences   — one document per user (upserted)
"""

from datetime import datetime, timezone, timedelta

from pymongo import MongoClient, DESCENDING
from pymongo.errors import PyMongoError

from config import MONGO_URI, MONGO_DATABASE
from logger import get_logger

log = get_logger(__name__)

_client: MongoClient | None = None


# ------------------------------------------------------------------
# Connection management
# ------------------------------------------------------------------

def get_db():
    """Return (and lazily create) the MongoDB database handle."""
    global _client
    try:
        if _client is None:
            kwargs: dict = {"serverSelectionTimeoutMS": 10000}
            if MONGO_URI.startswith("mongodb+srv://"):
                kwargs["tls"] = True
            _client = MongoClient(MONGO_URI, **kwargs)
            _client.admin.command("ping")
            log.info("MongoDB connection established.")
        return _client[MONGO_DATABASE]
    except PyMongoError as exc:
        log.critical("Cannot connect to MongoDB: %s", exc)
        raise


def close_connection():
    """Gracefully close the MongoDB connection on application exit."""
    global _client
    if _client:
        _client.close()
        log.info("MongoDB connection closed.")
        _client = None


# ------------------------------------------------------------------
# Activity Logs
# ------------------------------------------------------------------

def log_activity(user_id: int, user_name: str, action: str, details: str) -> None:
    """
    Insert one activity-log document.

    Supported action strings:
        registered, logged_in, created_group, joined_group,
        added_expense, settled_debt, created_trip
    """
    try:
        db = get_db()
        doc = {
            "user_id":   user_id,
            "user_name": user_name,
            "action":    action,
            "details":   details,
            "timestamp": datetime.now(tz=timezone.utc),
        }
        db.activity_logs.insert_one(doc)
        log.debug("Activity logged: user_id=%s action=%s", user_id, action)
    except PyMongoError as exc:
        # MongoDB logging failure must never crash the main application.
        log.error("Failed to log activity to MongoDB: %s", exc)


def get_recent_activity(user_id: int, limit: int = 10) -> list[dict]:
    """Return the most recent `limit` activity documents for a user."""
    try:
        db = get_db()
        cursor = (
            db.activity_logs
            .find({"user_id": user_id}, {"_id": 0})
            .sort("timestamp", DESCENDING)
            .limit(limit)
        )
        return list(cursor)
    except PyMongoError as exc:
        log.error("get_recent_activity failed: %s", exc)
        return []


def get_all_activity_for_group_members(member_ids: list[int], limit: int = 20) -> list[dict]:
    """Return recent activity for a set of user IDs (for group dashboard)."""
    try:
        db = get_db()
        cursor = (
            db.activity_logs
            .find({"user_id": {"$in": member_ids}}, {"_id": 0})
            .sort("timestamp", DESCENDING)
            .limit(limit)
        )
        return list(cursor)
    except PyMongoError as exc:
        log.error("get_all_activity_for_group_members failed: %s", exc)
        return []


# ------------------------------------------------------------------
# User Preferences
# ------------------------------------------------------------------

_DEFAULT_PREFERENCES = {
    "preferred_currency":    "PKR",
    "default_split_method":  "equal",
    "notifications_enabled": True,
    "theme":                 "dark",
}


def get_preferences(user_id: int) -> dict:
    """
    Return the preference document for a user.
    If none exists yet, return a dict of defaults without persisting —
    upsert only happens on an explicit update.
    """
    try:
        db = get_db()
        doc = db.user_preferences.find_one({"user_id": user_id}, {"_id": 0})
        if doc:
            return doc
        # Return defaults so the UI always has something to show.
        return {**_DEFAULT_PREFERENCES, "user_id": user_id}
    except PyMongoError as exc:
        log.error("get_preferences failed: %s", exc)
        return {**_DEFAULT_PREFERENCES, "user_id": user_id}


def update_preferences(user_id: int, updates: dict) -> None:
    """
    Upsert the user-preferences document.
    `updates` is a partial dict of fields to set/change.
    last_updated is always refreshed automatically.
    """
    try:
        db = get_db()
        updates["last_updated"] = datetime.now(tz=timezone.utc)
        db.user_preferences.update_one(
            {"user_id": user_id},
            {"$set": updates},
            upsert=True,
        )
        log.debug("Preferences updated for user_id=%s", user_id)
    except PyMongoError as exc:
        log.error("update_preferences failed: %s", exc)
        raise


def demo_reset_logs() -> None:
    """Clear activity logs and preferences for demo reset."""
    try:
        db = get_db()
        db.activity_logs.delete_many({})
        db.user_preferences.delete_many({})
        db.active_sessions.delete_many({})
        log.info("MongoDB demo data cleared")
    except PyMongoError as exc:
        log.error("demo_reset_logs failed: %s", exc)
        raise


# ------------------------------------------------------------------
# Indexes & session tracking (ADMS — MongoDB layer)
# ------------------------------------------------------------------

def ensure_indexes() -> None:
    """Create MongoDB indexes for logs and online-user queries."""
    try:
        db = get_db()
        db.activity_logs.create_index([("timestamp", DESCENDING)])
        db.activity_logs.create_index([("user_id", 1), ("timestamp", DESCENDING)])
        db.activity_logs.create_index([("action", 1)])
        db.active_sessions.create_index([("user_id", 1)], unique=True)
        db.active_sessions.create_index([("last_seen", DESCENDING)])
        db.user_preferences.create_index([("user_id", 1)], unique=True)
        log.info("MongoDB indexes ensured")
    except PyMongoError as exc:
        log.error("ensure_indexes failed: %s", exc)


def touch_session(user_id: int, user_name: str, email: str = "") -> None:
    """Mark user as online (upsert last_seen timestamp)."""
    try:
        db = get_db()
        now = datetime.now(tz=timezone.utc)
        db.active_sessions.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "user_id": user_id,
                    "user_name": user_name,
                    "email": email,
                    "last_seen": now,
                },
                "$setOnInsert": {"logged_in_at": now},
            },
            upsert=True,
        )
    except PyMongoError as exc:
        log.error("touch_session failed: %s", exc)


def remove_session(user_id: int) -> None:
    """Remove user from online list on logout."""
    try:
        db = get_db()
        db.active_sessions.delete_one({"user_id": user_id})
    except PyMongoError as exc:
        log.error("remove_session failed: %s", exc)


def get_online_users(within_minutes: int = 5) -> list[dict]:
    """Users seen within the last N minutes."""
    try:
        db = get_db()
        cutoff = datetime.now(tz=timezone.utc) - timedelta(minutes=within_minutes)
        cursor = (
            db.active_sessions
            .find({"last_seen": {"$gte": cutoff}}, {"_id": 0})
            .sort("last_seen", DESCENDING)
        )
        return list(cursor)
    except PyMongoError as exc:
        log.error("get_online_users failed: %s", exc)
        return []


def get_log_stats() -> dict:
    """Aggregate activity log statistics for the database monitor."""
    try:
        db = get_db()
        total = db.activity_logs.count_documents({})
        pipeline = [
            {"$group": {"_id": "$action", "count": {"$sum": 1}}},
            {"$sort": {"count": -1}},
        ]
        by_action = {r["_id"]: r["count"] for r in db.activity_logs.aggregate(pipeline)}
        recent = db.activity_logs.count_documents({
            "timestamp": {
                "$gte": datetime.now(tz=timezone.utc).replace(
                    hour=0, minute=0, second=0, microsecond=0
                )
            }
        })
        online = len(get_online_users(5))
        prefs = db.user_preferences.count_documents({})
        return {
            "total_logs": total,
            "logs_today": recent,
            "by_action": by_action,
            "online_users": online,
            "preference_docs": prefs,
        }
    except PyMongoError as exc:
        log.error("get_log_stats failed: %s", exc)
        return {"total_logs": 0, "logs_today": 0, "by_action": {}, "online_users": 0}


def get_all_logs(limit: int = 100) -> list[dict]:
    """Return recent activity logs for admin view."""
    try:
        db = get_db()
        cursor = (
            db.activity_logs
            .find({}, {"_id": 0})
            .sort("timestamp", DESCENDING)
            .limit(limit)
        )
        return list(cursor)
    except PyMongoError as exc:
        log.error("get_all_logs failed: %s", exc)
        return []

