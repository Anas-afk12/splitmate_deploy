"""
db_mysql.py — Thread-safe MySQL connection pool + all parameterised query helpers.
Rules enforced:
  • Zero raw-string SQL — every value uses %s placeholders.
  • Every cursor is opened with buffered=True, dictionary=True.
  • Every write function uses explicit COMMIT / ROLLBACK (ACID).
  • Connection pool (size 5) to support Flask's multi-threaded server safely.
"""
from __future__ import annotations
from decimal import Decimal
from mysql.connector import Error as MySQLError
from mysql.connector.pooling import MySQLConnectionPool
from config import MYSQL_CONFIG, MYSQL_POOL_SIZE
from logger import get_logger, log_transaction

_log = get_logger("splitmate.db_mysql")

# ── Build pool config (remove keys not accepted by pooling) ──────────
_pool_cfg = {k: v for k, v in MYSQL_CONFIG.items() if k != "consume_results"}
_pool_cfg["pool_name"] = "splitmate_pool"
_pool_cfg["pool_size"] = MYSQL_POOL_SIZE
_pool_cfg["pool_reset_session"] = True

_pool: MySQLConnectionPool | None = None


# ═══════════════════════════════════════════════════════════
#  Connection management
# ═══════════════════════════════════════════════════════════

def _get_pool() -> MySQLConnectionPool:
    global _pool
    if _pool is None:
        _pool = MySQLConnectionPool(**_pool_cfg)
        _log.debug("MySQL connection pool created (size=%s)", MYSQL_POOL_SIZE)
    return _pool


def get_connection():
    """Return a connection from the pool. Caller must call .close() to return it."""
    return _get_pool().get_connection()


def close_connection() -> None:
    """No-op for pool — connections are returned automatically via .close()."""
    _log.debug("close_connection() called — pool manages connections, nothing to do.")


def _cur(conn):
    """Return a buffered dictionary cursor on the given connection."""
    return conn.cursor(buffered=True, dictionary=True)


# ═══════════════════════════════════════════════════════════
#  Users
# ═══════════════════════════════════════════════════════════

def create_user(name: str, email: str, password_hash: str) -> int:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO users (name, email, password_hash) VALUES (%s, %s, %s)",
            (name, email, password_hash),
        )
        conn.commit()
        uid = cur.lastrowid
        _log.info("User created id=%s email=%s", uid, email)
        return uid
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_user_by_email(email: str) -> dict | None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT user_id, name, email, password_hash FROM users WHERE email = %s",
            (email,),
        )
        return cur.fetchone()
    finally:
        cur.close()
        conn.close()


def get_user_by_id(user_id: int) -> dict | None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT user_id, name, email FROM users WHERE user_id = %s",
            (user_id,),
        )
        return cur.fetchone()
    finally:
        cur.close()
        conn.close()


def get_all_users() -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT user_id, name, email, created_at FROM users ORDER BY name ASC"
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# ═══════════════════════════════════════════════════════════
#  Groups
# ═══════════════════════════════════════════════════════════

def create_group(name: str, description: str, created_by: int) -> int:
    """Create group and auto-join the creator — single ACID transaction."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO `groups` (name, description, created_by) VALUES (%s, %s, %s)",
            (name, description or "", created_by),
        )
        gid = cur.lastrowid
        cur.execute(
            "INSERT INTO group_members (group_id, user_id) VALUES (%s, %s)",
            (gid, created_by),
        )
        conn.commit()
        _log.info("Group created id=%s name=%s", gid, name)
        return gid
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_group_by_id(group_id: int) -> dict | None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT group_id, name, description, created_by FROM `groups` WHERE group_id = %s",
            (group_id,),
        )
        return cur.fetchone()
    finally:
        cur.close()
        conn.close()


def is_member_of_group(user_id: int, group_id: int) -> bool:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT 1 FROM group_members WHERE group_id = %s AND user_id = %s",
            (group_id, user_id),
        )
        return cur.fetchone() is not None
    finally:
        cur.close()
        conn.close()


def join_group(user_id: int, group_id: int) -> None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO group_members (group_id, user_id) VALUES (%s, %s)",
            (group_id, user_id),
        )
        conn.commit()
        _log.info("User %s joined group %s", user_id, group_id)
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_user_groups(user_id: int) -> list[dict]:
    """
    Returns list of dicts with keys:
      group_id, group_name, description, creator_name, created_at
    """
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT g.group_id,
                   g.name        AS group_name,
                   g.description,
                   u.name        AS creator_name,
                   g.created_at
              FROM `groups` g
              JOIN group_members gm ON g.group_id = gm.group_id
              JOIN users u          ON g.created_by = u.user_id
             WHERE gm.user_id = %s
             ORDER BY g.created_at DESC
            """,
            (user_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# Alias used by CLI modules
get_groups_for_user = get_user_groups


def get_group_members(group_id: int) -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT u.user_id, u.name, u.email, gm.joined_at
              FROM users u
              JOIN group_members gm ON u.user_id = gm.user_id
             WHERE gm.group_id = %s
             ORDER BY gm.joined_at ASC
            """,
            (group_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# ═══════════════════════════════════════════════════════════
#  Expenses  (ACID) — supports multiple payers
# ═══════════════════════════════════════════════════════════

def _compute_equal_shares(total: Decimal, member_ids: list[int]) -> dict[int, Decimal]:
    """Split total equally; remainder goes to first member."""
    n = len(member_ids)
    base = round(total / n, 2)
    shares = {uid: Decimal(str(base)) for uid in member_ids}
    remainder = total - sum(shares.values())
    if remainder != 0:
        shares[member_ids[0]] += remainder
    return shares


def _compute_debt_splits(
    total: Decimal,
    member_ids: list[int],
    payers: dict[int, Decimal],
) -> list[tuple[int, int, Decimal]]:
    """
    Given who paid what and equal shares, return debt rows:
    (debtor_id, creditor_id, amount).
    """
    shares = _compute_equal_shares(total, member_ids)
    paid = {uid: payers.get(uid, Decimal(0)) for uid in member_ids}
    net = {uid: paid[uid] - shares[uid] for uid in member_ids}

    debtors = {uid: -net[uid] for uid in member_ids if net[uid] < 0}
    creditors = {uid: net[uid] for uid in member_ids if net[uid] > 0}
    if not debtors or not creditors:
        return []

    total_credit = sum(creditors.values())
    debt_splits: list[tuple[int, int, Decimal]] = []
    for debtor_id, debt in debtors.items():
        remaining = debt
        cred_items = list(creditors.items())
        for i, (creditor_id, credit) in enumerate(cred_items):
            if i == len(cred_items) - 1:
                portion = remaining
            else:
                portion = round(debt * credit / total_credit, 2)
                remaining -= portion
            if portion > 0:
                debt_splits.append((debtor_id, creditor_id, portion))
    return debt_splits


def add_expense(
    group_id: int,
    description: str,
    amount: Decimal,
    paid_by: int,
    splits: list[tuple[int, Decimal]],
    payers: list[tuple[int, Decimal]] | None = None,
) -> int:
    """
    ACID transaction: INSERT expense → payers → debt splits → COMMIT.
    `payers` = [(user_id, amount_paid), ...]. If None, single payer (paid_by, amount).
    """
    if payers is None:
        payers = [(paid_by, amount)]
    member_ids = [uid for uid, _ in splits] if splits else [uid for uid, _ in payers]
    if not member_ids:
        member_ids = [uid for uid, _ in payers]

    payer_map = {uid: amt for uid, amt in payers}
    payer_total = sum(payer_map.values())
    if payer_total != amount:
        raise ValueError(
            f"Payer amounts ({payer_total}) must equal expense total ({amount})"
        )

    primary_payer = max(payer_map, key=lambda u: payer_map[u])
    debt_splits = _compute_debt_splits(amount, member_ids, payer_map)

    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO expenses (group_id, description, amount, paid_by, num_splits)"
            " VALUES (%s, %s, %s, %s, %s)",
            (group_id, description, amount, primary_payer, len(member_ids)),
        )
        expense_id = cur.lastrowid
        for uid, paid_amt in payers:
            cur.execute(
                "INSERT INTO expense_payers (expense_id, user_id, amount)"
                " VALUES (%s, %s, %s)",
                (expense_id, uid, paid_amt),
            )
        for debtor_id, creditor_id, debt_amt in debt_splits:
            cur.execute(
                "INSERT INTO expense_splits"
                " (expense_id, user_id, amount, creditor_id)"
                " VALUES (%s, %s, %s, %s)",
                (expense_id, debtor_id, debt_amt, creditor_id),
            )
        conn.commit()
        log_transaction(
            "add_expense", True,
            user_id=primary_payer, group_id=group_id, expense_id=expense_id,
        )
        return expense_id
    except MySQLError as exc:
        conn.rollback()
        log_transaction(
            "add_expense", False,
            user_id=primary_payer, group_id=group_id, Error=str(exc),
        )
        raise
    finally:
        cur.close()
        conn.close()


def get_payers_for_expense(expense_id: int) -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT ep.user_id, u.name, ep.amount
              FROM expense_payers ep
              JOIN users u ON ep.user_id = u.user_id
             WHERE ep.expense_id = %s
             ORDER BY ep.amount DESC
            """,
            (expense_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def _paid_by_user_sql() -> str:
    """SQL fragment: total amount user paid in a group (multi + legacy)."""
    return """
        SELECT COALESCE(SUM(x.amount), 0) AS paid FROM (
            SELECT ep.amount
              FROM expense_payers ep
              JOIN expenses e ON ep.expense_id = e.expense_id
             WHERE e.group_id = %s AND ep.user_id = %s
            UNION ALL
            SELECT e.amount
              FROM expenses e
             WHERE e.group_id = %s AND e.paid_by = %s
               AND NOT EXISTS (
                   SELECT 1 FROM expense_payers ep WHERE ep.expense_id = e.expense_id
               )
        ) x
    """


def _owed_by_user_sql() -> str:
    """SQL fragment: user's equal-share responsibility in a group."""
    return """
        SELECT COALESCE(SUM(e.amount / e.num_splits), 0) AS owed
          FROM expenses e
         WHERE e.group_id = %s
    """


def _creditor_join() -> str:
    return "COALESCE(es.creditor_id, e.paid_by)"


def get_expenses_for_group(group_id: int) -> list[dict]:
    """Returns expense_id, description, amount, paid_by_name, payers, created_at."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT e.expense_id, e.description, e.amount, e.num_splits,
                   u.name AS paid_by_name, e.created_at
              FROM expenses e
              JOIN users u ON e.paid_by = u.user_id
             WHERE e.group_id = %s
             ORDER BY e.created_at DESC
            """,
            (group_id,),
        )
        rows = cur.fetchall()
        for row in rows:
            cur.execute(
                """
                SELECT u.name, ep.amount
                  FROM expense_payers ep
                  JOIN users u ON ep.user_id = u.user_id
                 WHERE ep.expense_id = %s
                 ORDER BY ep.amount DESC
                """,
                (row["expense_id"],),
            )
            payers = cur.fetchall()
            if payers:
                row["payers"] = payers
                row["paid_by_name"] = ", ".join(
                    f"{p['name']} ({float(p['amount']):,.0f})" for p in payers
                )
        return rows
    finally:
        cur.close()
        conn.close()


def get_expense_by_id(expense_id: int) -> dict | None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT expense_id, group_id, description, amount, paid_by"
            " FROM expenses WHERE expense_id = %s",
            (expense_id,),
        )
        return cur.fetchone()
    finally:
        cur.close()
        conn.close()


def get_splits_for_expense(expense_id: int) -> list[dict]:
    """Returns split_id, name, amount, creditor_name, is_settled."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT es.split_id, u.name, es.amount, es.is_settled,
                   c.name AS creditor_name
              FROM expense_splits es
              JOIN users u ON es.user_id = u.user_id
              LEFT JOIN users c ON es.creditor_id = c.user_id
             WHERE es.expense_id = %s
             ORDER BY u.name
            """,
            (expense_id,),
        )
        rows = cur.fetchall()
        if rows:
            return rows
        # Legacy: show equal shares + payers when no debt rows
        cur.execute(
            "SELECT amount, num_splits FROM expenses WHERE expense_id = %s",
            (expense_id,),
        )
        exp = cur.fetchone()
        if not exp:
            return []
        share = round(Decimal(str(exp["amount"])) / exp["num_splits"], 2)
        cur.execute(
            """
            SELECT gm.user_id, u.name
              FROM expenses e
              JOIN group_members gm ON e.group_id = gm.group_id
              JOIN users u ON gm.user_id = u.user_id
             WHERE e.expense_id = %s
            """,
            (expense_id,),
        )
        return [
            {"split_id": None, "name": m["name"], "amount": share,
             "is_settled": 0, "creditor_name": "—"}
            for m in cur.fetchall()
        ]
    finally:
        cur.close()
        conn.close()


# ═══════════════════════════════════════════════════════════
#  Balances
# ═══════════════════════════════════════════════════════════

def get_balance_for_user_in_group(user_id: int, group_id: int) -> dict:
    """Return {paid, owed, net} as Decimal values, accounting for settlements."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(_paid_by_user_sql(), (group_id, user_id, group_id, user_id))
        paid = Decimal(str(cur.fetchone()["paid"]))
        cur.execute(_owed_by_user_sql(), (group_id,))
        owed = Decimal(str(cur.fetchone()["owed"]))
        # Add settlements paid by user (they paid someone = reduces what they owe)
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM settlements"
            " WHERE group_id = %s AND paid_by = %s",
            (group_id, user_id),
        )
        settled_out = Decimal(str(cur.fetchone()["s"]))
        # Add settlements received by user (someone paid them = reduces what they are owed)
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS s FROM settlements"
            " WHERE group_id = %s AND paid_to = %s",
            (group_id, user_id),
        )
        settled_in = Decimal(str(cur.fetchone()["s"]))
        # Net based on actual unsettled splits
        cur.execute(
            f"""SELECT COALESCE(SUM(es.amount),0) AS n
                FROM expense_splits es JOIN expenses e ON es.expense_id=e.expense_id
                WHERE e.group_id=%s AND es.user_id=%s AND es.is_settled=0
                AND es.user_id != {_creditor_join()}""",
            (group_id, user_id))
        you_owe_net = Decimal(str(cur.fetchone()["n"]))
        cur.execute(
            f"""SELECT COALESCE(SUM(es.amount),0) AS n
                FROM expense_splits es JOIN expenses e ON es.expense_id=e.expense_id
                WHERE e.group_id=%s AND {_creditor_join()}=%s
                AND es.user_id!=%s AND es.is_settled=0""",
            (group_id, user_id, user_id))
        owed_to_you_net = Decimal(str(cur.fetchone()["n"]))
        net = owed_to_you_net - you_owe_net
        return {"paid": paid, "owed": owed, "net": net}
    finally:
        cur.close()
        conn.close()


# Alias for backwards compat
get_balance_for_user = get_balance_for_user_in_group


def get_unsettled_debts_for_user(user_id: int, group_id: int) -> list[dict]:
    """
    Debts where current user owes money to someone else.
    Returns keys: split_id, expense_id, description, amount, creditor_id, creditor_name
    """
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            f"""
            SELECT es.split_id,
                   e.expense_id,
                   e.description,
                   es.amount,
                   u.user_id  AS creditor_id,
                   u.name     AS creditor_name
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
              JOIN users    u ON u.user_id = {_creditor_join()}
             WHERE e.group_id    = %s
               AND es.user_id   = %s
               AND es.is_settled = 0
               AND es.user_id != {_creditor_join()}
             ORDER BY e.created_at DESC
            """,
            (group_id, user_id),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# Alias used by CLI balances.py
get_unsettled_splits_owed_by_user = get_unsettled_debts_for_user


def get_amounts_owed_to_user(user_id: int, group_id: int) -> list[dict]:
    """
    Splits where others owe money to the current user.
    Returns keys: split_id, debtor_id, debtor_name, amount, description
    """
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            f"""
            SELECT es.split_id,
                   u.user_id  AS debtor_id,
                   u.name     AS debtor_name,
                   es.amount,
                   e.description
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
              JOIN users    u ON es.user_id    = u.user_id
             WHERE e.group_id    = %s
               AND {_creditor_join()} = %s
               AND es.user_id  != %s
               AND es.is_settled = 0
             ORDER BY e.created_at DESC
            """,
            (group_id, user_id, user_id),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# Alias used by CLI balances.py
get_unsettled_splits_owed_to_user = get_amounts_owed_to_user


def settle_split(
    user_id: int,
    group_id: int,
    split_ids: list[int],
    total_amount: Decimal,
    paid_to: int,
) -> None:
    """
    ACID transaction:
      UPDATE expense_splits SET is_settled=1 (for each split_id owned by user)
      INSERT into settlements
      COMMIT / ROLLBACK
    """
    conn = get_connection()
    cur = _cur(conn)
    try:
        for sid in split_ids:
            cur.execute(
                "UPDATE expense_splits SET is_settled = 1"
                " WHERE split_id = %s AND user_id = %s",
                (sid, user_id),
            )
        cur.execute(
            "INSERT INTO settlements (group_id, paid_by, paid_to, amount)"
            " VALUES (%s, %s, %s, %s)",
            (group_id, user_id, paid_to, total_amount),
        )
        conn.commit()
        log_transaction(
            "settle_debt", True,
            user_id=user_id, group_id=group_id, amount=total_amount,
        )
    except MySQLError as exc:
        conn.rollback()
        log_transaction(
            "settle_debt", False,
            user_id=user_id, group_id=group_id, Error=str(exc),
        )
        raise
    finally:
        cur.close()
        conn.close()


# ═══════════════════════════════════════════════════════════
#  Trips
# ═══════════════════════════════════════════════════════════

def create_trip(
    group_id: int,
    destination: str,
    trip_date: str,
    estimated_budget,
    created_by: int,
) -> int:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO trips"
            " (group_id, destination, trip_date, estimated_budget, created_by)"
            " VALUES (%s, %s, %s, %s, %s)",
            (group_id, destination, trip_date, estimated_budget, created_by),
        )
        conn.commit()
        tid = cur.lastrowid
        _log.info("Trip created id=%s destination=%s", tid, destination)
        return tid
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_trips_for_group(group_id: int) -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT t.trip_id, t.destination, t.trip_date,
                   t.estimated_budget, t.created_at,
                   u.name AS created_by_name
              FROM trips t
              JOIN users u ON t.created_by = u.user_id
             WHERE t.group_id = %s
             ORDER BY t.trip_date ASC
            """,
            (group_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def get_trip_by_id(trip_id: int) -> dict | None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT t.trip_id, t.group_id, t.destination, t.trip_date,
                   t.estimated_budget, u.name AS created_by_name
              FROM trips t
              JOIN users u ON t.created_by = u.user_id
             WHERE t.trip_id = %s
            """,
            (trip_id,),
        )
        return cur.fetchone()
    finally:
        cur.close()
        conn.close()


def upsert_trip_member(
    trip_id: int, user_id: int, max_budget, is_available: bool
) -> None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            INSERT INTO trip_members (trip_id, user_id, max_budget, is_available)
            VALUES (%s, %s, %s, %s)
            ON DUPLICATE KEY UPDATE max_budget = %s, is_available = %s
            """,
            (trip_id, user_id, max_budget, int(is_available),
             max_budget, int(is_available)),
        )
        conn.commit()
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def get_trip_members(trip_id: int) -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT u.user_id, u.name, tm.max_budget, tm.is_available
              FROM trip_members tm
              JOIN users u ON tm.user_id = u.user_id
             WHERE tm.trip_id = %s
             ORDER BY u.name
            """,
            (trip_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


# ═══════════════════════════════════════════════════════════
#  Dashboard aggregates
# ═══════════════════════════════════════════════════════════

def get_dashboard_data(user_id: int, group_id: int) -> dict:
    """
    Return a dict with four Decimal values:
      total_expenses, your_share, you_owe, owed_to_you
    """
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total"
            " FROM expenses WHERE group_id = %s",
            (group_id,),
        )
        total = Decimal(str(cur.fetchone()["total"]))

        cur.execute(
            """SELECT COALESCE(SUM(es.amount), 0) AS share
                FROM expense_splits es
                JOIN expenses e ON es.expense_id = e.expense_id
                WHERE e.group_id = %s AND es.user_id = %s
                AND e.num_splits > 1 AND es.creditor_id IS NULL""",
            (group_id, user_id))
        share = Decimal(str(cur.fetchone()["share"]))

        cur.execute(
            f"""
            SELECT COALESCE(SUM(es.amount), 0) AS you_owe
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
             WHERE e.group_id  = %s
               AND es.user_id  = %s
               AND es.is_settled = 0
               AND es.user_id != {_creditor_join()}
            """,
            (group_id, user_id),
        )
        you_owe = Decimal(str(cur.fetchone()["you_owe"]))

        cur.execute(
            f"""
            SELECT COALESCE(SUM(es.amount), 0) AS owed_to_you
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
             WHERE e.group_id   = %s
               AND {_creditor_join()} = %s
               AND es.user_id != %s
               AND es.is_settled = 0
            """,
            (group_id, user_id, user_id),
        )
        owed_to_you = Decimal(str(cur.fetchone()["owed_to_you"]))

        return {
            "total_expenses": total,
            "your_share":     share,
            "you_owe":        you_owe,
            "owed_to_you":    owed_to_you,
        }
    finally:
        cur.close()
        conn.close()


# ── Alias helpers for CLI dashboard.py ─────────────────────────────

def get_total_group_expenses(group_id: int) -> Decimal:
    """Total sum of all expenses in a group."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT COALESCE(SUM(amount), 0) AS total FROM expenses WHERE group_id = %s",
            (group_id,),
        )
        return Decimal(str(cur.fetchone()["total"]))
    finally:
        cur.close()
        conn.close()


def get_user_total_share_in_group(user_id: int, group_id: int) -> Decimal:
    """Total equal-share responsibility across all expenses in the group."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(_owed_by_user_sql(), (group_id,))
        return Decimal(str(cur.fetchone()["owed"]))
    finally:
        cur.close()
        conn.close()


def get_total_user_owes(user_id: int, group_id: int) -> Decimal:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            f"""
            SELECT COALESCE(SUM(es.amount), 0) AS you_owe
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
             WHERE e.group_id  = %s
               AND es.user_id  = %s
               AND es.is_settled = 0
               AND es.user_id != {_creditor_join()}
            """,
            (group_id, user_id),
        )
        return Decimal(str(cur.fetchone()["you_owe"]))
    finally:
        cur.close()
        conn.close()


def get_total_owed_to_user(user_id: int, group_id: int) -> Decimal:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            f"""
            SELECT COALESCE(SUM(es.amount), 0) AS owed_to_you
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
             WHERE e.group_id   = %s
               AND {_creditor_join()} = %s
               AND es.user_id != %s
               AND es.is_settled = 0
            """,
            (group_id, user_id, user_id),
        )
        return Decimal(str(cur.fetchone()["owed_to_you"]))
    finally:
        cur.close()
        conn.close()


def delete_trip(trip_id: int) -> None:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute("DELETE FROM trip_members WHERE trip_id = %s", (trip_id,))
        cur.execute("DELETE FROM trips WHERE trip_id = %s", (trip_id,))
        conn.commit()
    except MySQLError as exc:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()

def get_group_debt_ledger(group_id: int) -> list[dict]:
    """All unsettled debts in a group: who owes whom."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            f"""
            SELECT es.split_id,
                   e.expense_id,
                   e.description,
                   es.amount,
                   debtor.user_id  AS debtor_id,
                   debtor.name     AS debtor_name,
                   creditor.user_id AS creditor_id,
                   creditor.name    AS creditor_name,
                   e.created_at
              FROM expense_splits es
              JOIN expenses e      ON es.expense_id = e.expense_id
              JOIN users debtor    ON es.user_id    = debtor.user_id
              JOIN users creditor  ON creditor.user_id = {_creditor_join()}
             WHERE e.group_id = %s
               AND es.is_settled = 0
               AND es.user_id != {_creditor_join()}
             ORDER BY e.created_at DESC
            """,
            (group_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def get_group_member_balances(group_id: int) -> list[dict]:
    """Per-member paid, owed, net for every member in the group."""
    members = get_group_members(group_id)
    result = []
    for m in members:
        uid = m["user_id"]
        b = get_balance_for_user_in_group(uid, group_id)
        result.append({
            "user_id": uid,
            "name": m["name"],
            "email": m["email"],
            "paid": b["paid"],
            "owed": b["owed"],
            "net": b["net"],
        })
    return result


def add_manual_debt(
    group_id: int,
    debtor_id: int,
    creditor_id: int,
    amount: Decimal,
    description: str,
) -> int:
    """Record that debtor owes creditor (manual A-owes-B entry)."""
    desc = description or "Manual debt"
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "INSERT INTO expenses (group_id, description, amount, paid_by, num_splits)"
            " VALUES (%s, %s, %s, %s, 1)",
            (group_id, desc, amount, creditor_id),
        )
        expense_id = cur.lastrowid
        cur.execute(
            "INSERT INTO expense_payers (expense_id, user_id, amount)"
            " VALUES (%s, %s, %s)",
            (expense_id, creditor_id, amount),
        )
        cur.execute(
            "INSERT INTO expense_splits (expense_id, user_id, amount, creditor_id)"
            " VALUES (%s, %s, %s, %s)",
            (expense_id, debtor_id, amount, creditor_id),
        )
        conn.commit()
        return expense_id
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def record_payment(
    group_id: int,
    payer_id: int,
    payee_id: int,
    amount: Decimal,
    split_ids: list[int] | None = None,
) -> None:
    """
    Record a payment from payer to payee.
    If split_ids given, settle those. Otherwise auto-match unsettled debts.
    """
    if split_ids:
        settle_split(payer_id, group_id, split_ids, amount, payee_id)
        return
    debts = get_unsettled_debts_for_user(payer_id, group_id)
    matching = [d for d in debts if d["creditor_id"] == payee_id]
    if not matching:
        all_ids = [d["split_id"] for d in debts if d["creditor_id"] == payee_id]
        settle_split(payer_id, group_id, all_ids, amount, payee_id)
        return
    remaining = amount
    ids_to_settle: list[int] = []
    for d in matching:
        if remaining <= 0:
            break
        ids_to_settle.append(d["split_id"])
        remaining -= Decimal(str(d["amount"]))
    settle_split(payer_id, group_id, ids_to_settle, amount, payee_id)


def get_settlements_for_group(group_id: int) -> list[dict]:
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            """
            SELECT s.settlement_id, s.amount, s.settled_at,
                   payer.name AS paid_by_name,
                   payee.name AS paid_to_name
              FROM settlements s
              JOIN users payer ON s.paid_by = payer.user_id
              JOIN users payee ON s.paid_to = payee.user_id
             WHERE s.group_id = %s
             ORDER BY s.settled_at DESC
            """,
            (group_id,),
        )
        return cur.fetchall()
    finally:
        cur.close()
        conn.close()


def get_user_payment_stats(user_id: int, group_id: int) -> dict:
    """Settlements made vs unsettled debt count for reliability scoring."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT COUNT(*) AS n FROM settlements"
            " WHERE group_id = %s AND paid_by = %s",
            (group_id, user_id),
        )
        settlements = int(cur.fetchone()["n"])
        cur.execute(
            f"""
            SELECT COUNT(*) AS n
              FROM expense_splits es
              JOIN expenses e ON es.expense_id = e.expense_id
             WHERE e.group_id = %s AND es.user_id = %s
               AND es.is_settled = 0 AND es.user_id != {_creditor_join()}
            """,
            (group_id, user_id),
        )
        unsettled = int(cur.fetchone()["n"])
        return {"settlements_made": settlements, "unsettled_debts": unsettled}
    finally:
        cur.close()
        conn.close()


def get_trip_summary(trip_id: int) -> dict:
    """Trip details + members + recommended budget logic."""
    trip = get_trip_by_id(trip_id)
    if not trip:
        return {}
    members = get_trip_members(trip_id)
    available = [m for m in members if m["is_available"]]
    not_available = [m for m in members if not m["is_available"]]
    budgets = [
        float(m["max_budget"]) for m in available
        if m["max_budget"] is not None
    ]
    recommended = min(budgets) if budgets else None
    return {
        "trip": trip,
        "members": members,
        "available_count": len(available),
        "unavailable_count": len(not_available),
        "recommended_budget": recommended,
    }


def demo_reset_data() -> None:
    """Clear all transactional data (keeps schema)."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in (
            "audit_trail", "settlements", "expense_splits", "expense_payers", "expenses",
            "trip_members", "trips", "group_members", "groups", "users",
        ):
            cur.execute(f"DELETE FROM `{table}`")
        cur.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()
        _log.info("Demo reset: all data cleared")
    except MySQLError:
        conn.rollback()
        raise
    finally:
        cur.close()
        conn.close()


def seed_demo_data(users: list[tuple[str, str, str]]) -> dict:
    """
    Seed demo users/groups/expenses. `users` = list of (name, email, password_hash).
    Returns summary dict with created ids.
    """
    if not users:
        return {}
    u1 = create_user(users[0][0], users[0][1], users[0][2])
    u2 = create_user(users[1][0], users[1][1], users[1][2]) if len(users) > 1 else u1
    gid = create_group("Weekend Trip", "Demo group for testing", u1)
    if u2 != u1:
        join_group(u2, gid)
    eid = add_expense(
        gid, "Dinner at Cafe", Decimal("1200.00"), u1,
        [(u1, Decimal("600.00")), (u2, Decimal("600.00"))],
        payers=[(u1, Decimal("1200.00"))],
    )
    tid = create_trip(gid, "Murree", "2026-07-01", 15000, u1)
    upsert_trip_member(tid, u1, 8000, True)
    upsert_trip_member(tid, u2, 6000, True)
    return {
        "user_ids": [u1, u2],
        "group_id": gid,
        "expense_id": eid,
        "trip_id": tid,
    }


def get_mysql_table_counts() -> dict:
    """Row counts per table — for ADMS database monitor."""
    tables = [
        "users", "groups", "group_members", "expenses", "expense_payers",
        "expense_splits", "settlements", "trips", "trip_members", "audit_trail",
    ]
    conn = get_connection()
    cur = _cur(conn)
    counts = {}
    try:
        for table in tables:
            cur.execute(f"SELECT COUNT(*) AS n FROM `{table}`")
            counts[table] = int(cur.fetchone()["n"])
        return counts
    finally:
        cur.close()
        conn.close()


def get_audit_trail(limit: int = 50) -> list[dict]:
    """MySQL audit trail (trigger-populated) for hybrid DB demo."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.execute(
            "SELECT audit_id, table_name, action, record_id, details, created_at"
            " FROM audit_trail ORDER BY created_at DESC LIMIT %s",
            (limit,),
        )
        return cur.fetchall()
    except MySQLError:
        return []
    finally:
        cur.close()
        conn.close()


def get_group_summary_sp(group_id: int) -> dict | None:
    """Call stored procedure sp_group_summary (ADMS demo)."""
    conn = get_connection()
    cur = _cur(conn)
    try:
        cur.callproc("sp_group_summary", [group_id])
        for result in cur.stored_results():
            row = result.fetchone()
            if row:
                return row
        return None
    except MySQLError:
        return None
    finally:
        cur.close()
        conn.close()


def get_adms_schema_info() -> dict:
    """Metadata about ADMS features installed in MySQL."""
    conn = get_connection()
    cur = _cur(conn)
    info = {"views": [], "procedures": [], "triggers": [], "indexes_count": 0}
    try:
        cur.execute(
            "SELECT TABLE_NAME FROM information_schema.VIEWS"
            " WHERE TABLE_SCHEMA = DATABASE()"
        )
        info["views"] = [r["TABLE_NAME"] for r in cur.fetchall()]
        cur.execute(
            "SELECT ROUTINE_NAME FROM information_schema.ROUTINES"
            " WHERE ROUTINE_SCHEMA = DATABASE() AND ROUTINE_TYPE = 'PROCEDURE'"
        )
        info["procedures"] = [r["ROUTINE_NAME"] for r in cur.fetchall()]
        cur.execute(
            "SELECT TRIGGER_NAME FROM information_schema.TRIGGERS"
            " WHERE TRIGGER_SCHEMA = DATABASE()"
        )
        info["triggers"] = [r["TRIGGER_NAME"] for r in cur.fetchall()]
        cur.execute(
            "SELECT COUNT(*) AS n FROM information_schema.STATISTICS"
            " WHERE TABLE_SCHEMA = DATABASE() AND INDEX_NAME != 'PRIMARY'"
        )
        info["indexes_count"] = int(cur.fetchone()["n"])
        return info
    except MySQLError:
        return info
    finally:
        cur.close()
        conn.close()
