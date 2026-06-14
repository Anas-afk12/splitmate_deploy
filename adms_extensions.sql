-- ============================================================
--  SplitMate — ADMS Course Extensions
--  Hybrid DB design: MySQL (relational/ACID) + MongoDB (logs)
--
--  ADMS concepts demonstrated:
--    • 3NF schema (see setup.sql)
--    • Indexes on FK / query columns
--    • SQL Views (virtual tables for reporting)
--    • Stored Procedures (encapsulated business logic)
--    • Triggers (automatic audit trail on writes)
--    • CHECK + FK constraints (referential integrity)
-- ============================================================
USE splitmate;

-- ── Performance indexes (run via setup_db.sh — skips if exist) ─
-- See adms_indexes.sql

-- ── Audit trail (MySQL side of hybrid logging) ──────────────
CREATE TABLE IF NOT EXISTS audit_trail (
    audit_id   INT          NOT NULL AUTO_INCREMENT,
    table_name VARCHAR(50)  NOT NULL,
    action     VARCHAR(20)  NOT NULL,
    record_id  INT,
    details    VARCHAR(500),
    created_at DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (audit_id),
    INDEX idx_audit_table (table_name),
    INDEX idx_audit_time  (created_at)
);

-- ── View: group expense totals ──────────────────────────────
CREATE OR REPLACE VIEW vw_group_expense_totals AS
SELECT
    g.group_id,
    g.name AS group_name,
    COUNT(e.expense_id) AS expense_count,
    COALESCE(SUM(e.amount), 0) AS total_spent,
    MAX(e.created_at) AS last_expense_at
FROM `groups` g
LEFT JOIN expenses e ON e.group_id = g.group_id
GROUP BY g.group_id, g.name;

-- ── View: unsettled debt summary per user per group ─────────
CREATE OR REPLACE VIEW vw_unsettled_debts AS
SELECT
    e.group_id,
    es.user_id,
    u.name AS user_name,
    COUNT(*) AS unsettled_count,
    COALESCE(SUM(es.amount), 0) AS total_owed
FROM expense_splits es
JOIN expenses e ON es.expense_id = e.expense_id
JOIN users u ON es.user_id = u.user_id
WHERE es.is_settled = 0
GROUP BY e.group_id, es.user_id, u.name;

-- ── View: trip readiness summary ────────────────────────────
CREATE OR REPLACE VIEW vw_trip_summary AS
SELECT
    t.trip_id,
    t.group_id,
    t.destination,
    t.trip_date,
    t.estimated_budget,
    COUNT(tm.tm_id) AS members_responded,
    SUM(CASE WHEN tm.is_available = 1 THEN 1 ELSE 0 END) AS available_count,
    MIN(CASE WHEN tm.is_available = 1 THEN tm.max_budget END) AS min_available_budget
FROM trips t
LEFT JOIN trip_members tm ON tm.trip_id = t.trip_id
GROUP BY t.trip_id, t.group_id, t.destination, t.trip_date, t.estimated_budget;

-- ── Stored procedure: group summary stats ─────────────────────
DROP PROCEDURE IF EXISTS sp_group_summary;
DELIMITER //
CREATE PROCEDURE sp_group_summary(IN p_group_id INT)
BEGIN
    SELECT
        g.group_id,
        g.name,
        (SELECT COUNT(*) FROM group_members gm WHERE gm.group_id = g.group_id) AS member_count,
        (SELECT COUNT(*) FROM expenses e WHERE e.group_id = g.group_id) AS expense_count,
        (SELECT COALESCE(SUM(amount), 0) FROM expenses e WHERE e.group_id = g.group_id) AS total_spent,
        (SELECT COUNT(*) FROM settlements s WHERE s.group_id = g.group_id) AS settlement_count,
        (SELECT COUNT(*) FROM trips tr WHERE tr.group_id = g.group_id) AS trip_count
    FROM `groups` g
    WHERE g.group_id = p_group_id;
END //
DELIMITER ;

-- ── Trigger: audit new expenses ─────────────────────────────
DROP TRIGGER IF EXISTS trg_expense_insert_audit;
DELIMITER //
CREATE TRIGGER trg_expense_insert_audit
AFTER INSERT ON expenses
FOR EACH ROW
BEGIN
    INSERT INTO audit_trail (table_name, action, record_id, details)
    VALUES (
        'expenses', 'INSERT', NEW.expense_id,
        CONCAT('PKR ', NEW.amount, ' — ', NEW.description)
    );
END //
DELIMITER ;

-- ── Trigger: audit settlements ────────────────────────────────
DROP TRIGGER IF EXISTS trg_settlement_insert_audit;
DELIMITER //
CREATE TRIGGER trg_settlement_insert_audit
AFTER INSERT ON settlements
FOR EACH ROW
BEGIN
    INSERT INTO audit_trail (table_name, action, record_id, details)
    VALUES (
        'settlements', 'INSERT', NEW.settlement_id,
        CONCAT('PKR ', NEW.amount, ' paid_by=', NEW.paid_by, ' paid_to=', NEW.paid_to)
    );
END //
DELIMITER ;
