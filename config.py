"""
config.py — Load environment variables and expose typed config objects.
Supports local .env, Railway reference variables, and DATABASE_URL / MYSQL_URL.
"""
import os
from urllib.parse import urlparse, unquote

from dotenv import load_dotenv

load_dotenv()


def _first(*keys: str, default: str | None = None) -> str | None:
    """Return the first non-empty environment variable from a list of keys."""
    for key in keys:
        value = os.getenv(key)
        if value is not None and str(value).strip() != "":
            return str(value).strip()
    return default


def _require_one(*keys: str) -> str:
    """Raise EnvironmentError if none of the env variables are set."""
    value = _first(*keys)
    if value is None:
        joined = ", ".join(keys)
        raise EnvironmentError(
            f"Missing required environment variable (one of): {joined}\n"
            "Local: copy .env.example to .env\n"
            "Railway: add a MySQL plugin and reference ${{MySQL.MYSQLHOST}}, etc."
        )
    return value


def _parse_database_url(url: str) -> dict:
    """Parse mysql:// or mysql+pymysql:// style URLs (Railway MYSQL_URL)."""
    normalized = url.replace("mysql+pymysql://", "mysql://", 1)
    if normalized.startswith("mysql://"):
        parsed = urlparse(normalized)
        database = (parsed.path or "/").lstrip("/") or "railway"
        return {
            "host": parsed.hostname or "localhost",
            "port": parsed.port or 3306,
            "user": unquote(parsed.username or ""),
            "password": unquote(parsed.password or ""),
            "database": database,
        }
    return {}


def _mysql_settings() -> dict:
    """Resolve MySQL connection settings from env (Railway + local)."""
    url = _first("MYSQL_URL", "DATABASE_URL", "MYSQL_PUBLIC_URL")
    if url and url.startswith(("mysql://", "mysql+pymysql://")):
        return _parse_database_url(url)

    return {
        "host": _require_one("MYSQL_HOST", "MYSQLHOST"),
        "port": int(_first("MYSQL_PORT", "MYSQLPORT", default="3306") or "3306"),
        "user": _require_one("MYSQL_USER", "MYSQLUSER"),
        "password": _first("MYSQL_PASSWORD", "MYSQLPASSWORD", default="") or "",
        "database": _require_one("MYSQL_DATABASE", "MYSQLDATABASE"),
    }


def _mongo_settings() -> tuple[str, str]:
    """Resolve MongoDB URI and database name."""
    uri = _first(
        "MONGO_URI",
        "MONGO_URL",
        "MONGODB_URI",
        "MONGODB_URL",
        default="mongodb://localhost:27017/",
    )
    database = _first("MONGO_DATABASE", "MONGODB_DATABASE", default="splitmate_logs")
    return uri or "mongodb://localhost:27017/", database or "splitmate_logs"


_mysql = _mysql_settings()
_mongo_uri, _mongo_db = _mongo_settings()

# Railway / cloud MySQL often needs SSL on public proxy connections
_ssl_default = "true" if (
    _mysql["host"].endswith(".rlwy.net")
    or _mysql["host"].endswith(".railway.app")
    or os.getenv("RAILWAY_ENVIRONMENT")
) else "false"
_use_ssl = _first("MYSQL_SSL", default=_ssl_default).lower() in ("1", "true", "yes")

MYSQL_CONFIG: dict = {
    "host": _mysql["host"],
    "port": _mysql["port"],
    "user": _mysql["user"],
    "password": _mysql["password"],
    "database": _mysql["database"],
    "autocommit": False,
    "connection_timeout": int(_first("MYSQL_CONNECT_TIMEOUT", default="30") or "30"),
    "charset": "utf8mb4",
    "consume_results": True,
}

if _use_ssl:
    MYSQL_CONFIG["ssl_disabled"] = False
    # Railway proxy certs — verify identity without a custom CA bundle
    MYSQL_CONFIG["ssl_verify_cert"] = _first("MYSQL_SSL_VERIFY", default="false").lower() in (
        "1", "true", "yes",
    )

MONGO_URI: str = _mongo_uri
MONGO_DATABASE: str = _mongo_db

MYSQL_POOL_SIZE: int = int(_first("MYSQL_POOL_SIZE", default="10") or "10")
SECRET_KEY: str = _first("SECRET_KEY", default="change-me-in-production") or "change-me-in-production"
GUNICORN_WORKERS: int = int(_first("GUNICORN_WORKERS", default="2") or "2")
PORT: int = int(_first("PORT", default="5000") or "5000")
# Convenience alias used by init_db.py
MYSQL_DATABASE: str = _mysql['database']
