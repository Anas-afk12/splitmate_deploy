"""
auth.py — User registration and login with bcrypt password hashing.

Session state is a plain dict kept in memory for the runtime of the
process. No tokens, no files — the session disappears when the app exits.
"""

import bcrypt
import getpass
import re
import traceback

import db_mysql as mysql
import db_mongo as mongo
from logger import get_logger

log = get_logger(__name__)

# In-memory session: set after a successful login, cleared on logout.
_session: dict | None = None

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


# ------------------------------------------------------------------
# Internal helpers
# ------------------------------------------------------------------

def _hash_password(plain: str) -> str:
    """Hash a plain-text password with bcrypt (cost factor 12)."""
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt(rounds=12)).decode("utf-8")


def _verify_password(plain: str, hashed: str) -> bool:
    """Return True if plain matches the stored bcrypt hash."""
    return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))


# ------------------------------------------------------------------
# Public API
# ------------------------------------------------------------------

def register() -> bool:
    """
    Interactive user registration flow.
    Returns True on success, False if the user aborts or an error occurs.
    """
    print("\n--- Register ---")
    try:
        name = input("Full name: ").strip()
        if not name:
            print("[!] Name cannot be empty.")
            return False

        email = input("Email: ").strip().lower()
        if not _EMAIL_RE.match(email):
            print("[!] Invalid email format.")
            return False

        # Check duplicate before hashing (cheaper).
        existing = mysql.get_user_by_email(email)
        if existing:
            print("[!] An account with that email already exists.")
            return False

        password = getpass.getpass("Password (min 6 chars): ")
        if len(password) < 6:
            print("[!] Password must be at least 6 characters.")
            return False

        confirm = getpass.getpass("Confirm password: ")
        if password != confirm:
            print("[!] Passwords do not match.")
            return False

        password_hash = _hash_password(password)
        user_id = mysql.create_user(name, email, password_hash)

        mongo.log_activity(
            user_id=user_id,
            user_name=name,
            action="registered",
            details=f"New account created with email {email}",
        )

        print(f"\n[✓] Welcome, {name}! Your account has been created. Please log in.")
        log.info("New user registered: user_id=%s email=%s", user_id, email)
        return True

    except Exception as exc:
        log.error("register() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Registration failed: {exc}")
        return False


def login() -> bool:
    """
    Interactive login flow.
    Returns True on success (session is populated), False otherwise.
    """
    global _session
    print("\n--- Login ---")
    try:
        email = input("Email: ").strip().lower()
        password = getpass.getpass("Password: ")

        user = mysql.get_user_by_email(email)
        if not user:
            print("[!] No account found with that email.")
            return False

        if not _verify_password(password, user["password_hash"]):
            print("[!] Incorrect password.")
            log.warning("Failed login attempt for email=%s", email)
            return False

        _session = {
            "user_id": user["user_id"],
            "name":    user["name"],
            "email":   user["email"],
        }

        mongo.log_activity(
            user_id=user["user_id"],
            user_name=user["name"],
            action="logged_in",
            details=f"User logged in from terminal session",
        )

        print(f"\n[✓] Welcome back, {user['name']}!")
        log.info("User logged in: user_id=%s", user["user_id"])
        return True

    except Exception as exc:
        log.error("login() failed: %s\n%s", exc, traceback.format_exc())
        print(f"[!] Login failed: {exc}")
        return False


def logout() -> None:
    """Clear the in-memory session."""
    global _session
    if _session:
        print(f"\n[✓] Goodbye, {_session['name']}!")
        log.info("User logged out: user_id=%s", _session["user_id"])
    _session = None


def get_session() -> dict | None:
    """Return the current session dict, or None if not logged in."""
    return _session


def require_session() -> dict:
    """
    Return the session dict, raising RuntimeError if not logged in.
    Called by feature modules that must only run when authenticated.
    """
    if _session is None:
        raise RuntimeError("Not logged in. Please log in first.")
    return _session
