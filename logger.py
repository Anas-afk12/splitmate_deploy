"""
logger.py — Centralised logging for SplitMate.

Every ACID transaction result is printed to the terminal in colour
AND written to logs/app.log via log_transaction().
"""
import logging
import os
from logging.handlers import RotatingFileHandler

os.makedirs("logs", exist_ok=True)


def get_logger(name: str) -> logging.Logger:
    """Return (or create) a named logger under the splitmate.* namespace."""
    logger = logging.getLogger(name)
    if logger.handlers:
        return logger
    logger.setLevel(logging.DEBUG)

    # File handler — DEBUG+, rotating 5 MB × 3 backups
    fh = RotatingFileHandler(
        "logs/app.log",
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )

    # Console handler — WARNING+ only (keeps terminal clean)
    ch = logging.StreamHandler()
    ch.setLevel(logging.WARNING)
    ch.setFormatter(logging.Formatter("%(levelname)s: %(message)s"))

    logger.addHandler(fh)
    logger.addHandler(ch)
    return logger


def log_transaction(action: str, success: bool, **kwargs) -> None:
    """
    Print ACID transaction result to the terminal (colour-coded) and
    write the same line to logs/app.log.

    Success format:
        [TRANSACTION] add_expense | user_id=1 | group_id=2 | COMMITTED ✓
    Failure format:
        [TRANSACTION] settle_debt | user_id=1 | ROLLED BACK ✗ | Error: ...
    """
    logger = get_logger("splitmate.transaction")
    details = " | ".join(f"{k}={v}" for k, v in kwargs.items())
    if success:
        msg = f"[TRANSACTION] {action} | {details} | COMMITTED ✓"
        print(f"  \033[32m{msg}\033[0m")   # green
    else:
        msg = f"[TRANSACTION] {action} | {details} | ROLLED BACK ✗"
        print(f"  \033[31m{msg}\033[0m")   # red
    logger.info(msg)
