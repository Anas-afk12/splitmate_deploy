"""
init_db.py — Apply MySQL schema on deploy (idempotent).

Runs automatically before gunicorn on Railway so a fresh MySQL instance
has all tables, views, triggers, and indexes without manual setup_db.sh.
"""
from __future__ import annotations

import sys
from pathlib import Path

import db_mysql as mysql
from config import MYSQL_DATABASE
from logger import get_logger

log = get_logger(__name__)
ROOT = Path(__file__).resolve().parent

_SKIP_PREFIXES = ("CREATE DATABASE", "USE ")


def _parse_sql_file(path: Path) -> list[str]:
    """Parse a .sql file into executable statements (handles DELIMITER blocks)."""
    text = path.read_text(encoding="utf-8")
    delimiter = ";"
    statements: list[str] = []
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        if not buffer:
            return
        stmt = "\n".join(buffer).strip()
        if stmt.endswith(delimiter):
            stmt = stmt[: -len(delimiter)].strip()
        if stmt:
            statements.append(stmt)
        buffer = []

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue

        upper = stripped.upper()
        if upper.startswith("DELIMITER "):
            flush()
            delimiter = stripped.split(None, 1)[1]
            continue

        if any(upper.startswith(prefix) for prefix in _SKIP_PREFIXES):
            continue

        buffer.append(line)
        if stripped.endswith(delimiter):
            flush()

    flush()
    return statements


def _substitute_schema(sql: str, database: str) -> str:
    """Replace hardcoded 'splitmate' schema refs for Railway DB names."""
    return sql.replace("TABLE_SCHEMA='splitmate'", f"TABLE_SCHEMA='{database}'")


def _table_exists(table: str) -> bool:
    conn = mysql.get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT COUNT(*) FROM information_schema.tables"
            " WHERE table_schema = %s AND table_name = %s",
            (MYSQL_DATABASE, table),
        )
        return int(cur.fetchone()[0]) > 0
    finally:
        cur.close()
        conn.close()


def _run_statement(sql: str) -> None:
    conn = mysql.get_connection()
    cur = conn.cursor()
    try:
        cur.execute(sql)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def _run_file(path: Path, *, ignore_errors: bool = False) -> None:
    if not path.exists():
        log.warning("SQL file not found, skipping: %s", path)
        return

    for stmt in _parse_sql_file(path):
        stmt = _substitute_schema(stmt, MYSQL_DATABASE)
        try:
            _run_statement(stmt)
        except Exception as exc:
            err = str(exc).lower()
            # Idempotent re-runs: skip already-applied objects
            if ignore_errors or any(
                token in err
                for token in (
                    "already exists",
                    "duplicate",
                    "can't drop",
                    "doesn't exist",
                )
            ):
                log.debug("Skipped (%s): %s", exc, stmt[:80])
                continue
            raise


def init_database() -> None:
    """Ensure schema exists. Safe to call on every deploy."""
    log.info("Checking MySQL schema (database=%s)…", MYSQL_DATABASE)

    if not _table_exists("users"):
        log.info("Fresh database — applying setup.sql")
        _run_file(ROOT / "setup.sql")
    else:
        log.info("Core tables present — skipping setup.sql")

    _run_file(ROOT / "migrate_multi_payer.sql", ignore_errors=True)
    _run_file(ROOT / "adms_extensions.sql", ignore_errors=True)

    for stmt in _parse_sql_file(ROOT / "adms_indexes.sql"):
        try:
            _run_statement(stmt)
        except Exception as exc:
            if "duplicate" in str(exc).lower():
                continue
            log.debug("Index skipped: %s", exc)

    log.info("MySQL schema ready.")


def main() -> int:
    try:
        conn = mysql.get_connection()
        conn.close()
        init_database()
        return 0
    except Exception as exc:
        log.critical("Database initialization failed: %s", exc)
        print(f"Database initialization failed: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
