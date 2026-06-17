-- ============================================================
--  SplitMate — MySQL Schema (ADMS Hybrid Project)
--  Relational layer: users, groups, expenses, trips (3NF)
--  NoSQL layer: MongoDB activity_logs, sessions (see db_mongo.py)
--  Extensions: adms_extensions.sql (views, triggers, procedures)
-- ============================================================
CREATE DATABASE IF NOT EXISTS splitmate
    CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;
USE splitmate;
-- ─────────────────────────────────────────────
--  users
--  1NF: all attributes atomic, no repeating groups
--  2NF: single PK (user_id) — no partial deps
--  3NF: name, email, password_hash depend only
--       on user_id, no transitive dependencies
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    user_id       INT           NOT NULL AUTO_INCREMENT,
    name          VARCHAR(100)  NOT NULL,
    email         VARCHAR(150)  NOT NULL,
    password_hash VARCHAR(255)  NOT NULL,
    created_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (user_id),
    UNIQUE KEY uq_users_email (email)
);
-- ─────────────────────────────────────────────
--  groups
--  3NF: name, description, created_by depend
--       only on group_id — no transitive deps
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS `groups` (
    group_id    INT           NOT NULL AUTO_INCREMENT,
    name        VARCHAR(100)  NOT NULL,
    description VARCHAR(255),
    created_by  INT           NOT NULL,
    created_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (group_id),
    FOREIGN KEY (created_by) REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  group_members  (junction / bridge table)
--  3NF: joined_at depends on (group_id, user_id)
--       composite key — no partial or transitive deps
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS group_members (
    member_id INT      NOT NULL AUTO_INCREMENT,
    group_id  INT      NOT NULL,
    user_id   INT      NOT NULL,
    joined_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (member_id),
    UNIQUE KEY uq_gm (group_id, user_id),
    FOREIGN KEY (group_id) REFERENCES `groups`(group_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id)  REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  expenses
--  3NF: all non-key columns depend only on
--       expense_id — no transitive deps
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS expenses (
    expense_id  INT           NOT NULL AUTO_INCREMENT,
    group_id    INT           NOT NULL,
    description VARCHAR(255)  NOT NULL,
    amount      DECIMAL(12,2) NOT NULL,
    paid_by     INT           NOT NULL,
    num_splits  INT           NOT NULL DEFAULT 1,
    created_at  DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (expense_id),
    CONSTRAINT chk_exp_amount CHECK (amount > 0),
    FOREIGN KEY (group_id) REFERENCES `groups`(group_id) ON DELETE CASCADE,
    FOREIGN KEY (paid_by)  REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  expense_payers  (multiple payers per expense)
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS expense_payers (
    payer_id   INT           NOT NULL AUTO_INCREMENT,
    expense_id INT           NOT NULL,
    user_id    INT           NOT NULL,
    amount     DECIMAL(12,2) NOT NULL,
    PRIMARY KEY (payer_id),
    UNIQUE KEY uq_ep (expense_id, user_id),
    CONSTRAINT chk_ep_amount CHECK (amount > 0),
    FOREIGN KEY (expense_id) REFERENCES expenses(expense_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id)    REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  expense_splits
--  3NF: amount and is_settled depend on
--       (expense_id, user_id) composite key
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS expense_splits (
    split_id    INT           NOT NULL AUTO_INCREMENT,
    expense_id  INT           NOT NULL,
    user_id     INT           NOT NULL,
    amount      DECIMAL(12,2) NOT NULL,
    creditor_id INT,
    is_settled  TINYINT(1)    NOT NULL DEFAULT 0,
    PRIMARY KEY (split_id),
    CONSTRAINT chk_split_amount CHECK (amount > 0),
    FOREIGN KEY (expense_id)  REFERENCES expenses(expense_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id)     REFERENCES users(user_id),
    FOREIGN KEY (creditor_id) REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  settlements
--  3NF: all non-key columns depend only on
--       settlement_id — no transitive deps
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS settlements (
    settlement_id INT           NOT NULL AUTO_INCREMENT,
    group_id      INT           NOT NULL,
    paid_by       INT           NOT NULL,
    paid_to       INT           NOT NULL,
    amount        DECIMAL(12,2) NOT NULL,
    settled_at    DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (settlement_id),
    CONSTRAINT chk_set_amount CHECK (amount > 0),
    FOREIGN KEY (group_id) REFERENCES `groups`(group_id) ON DELETE CASCADE,
    FOREIGN KEY (paid_by)  REFERENCES users(user_id),
    FOREIGN KEY (paid_to)  REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  trips
--  3NF: all columns depend only on trip_id
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS trips (
    trip_id          INT           NOT NULL AUTO_INCREMENT,
    group_id         INT           NOT NULL,
    destination      VARCHAR(150)  NOT NULL,
    trip_date        DATE          NOT NULL,
    estimated_budget DECIMAL(12,2),
    created_by       INT           NOT NULL,
    created_at       DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (trip_id),
    FOREIGN KEY (group_id)   REFERENCES `groups`(group_id) ON DELETE CASCADE,
    FOREIGN KEY (created_by) REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  trip_members
--  3NF: max_budget and is_available depend on
--       (trip_id, user_id) composite key
-- ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS trip_members (
    tm_id        INT           NOT NULL AUTO_INCREMENT,
    trip_id      INT           NOT NULL,
    user_id      INT           NOT NULL,
    max_budget   DECIMAL(12,2),
    is_available TINYINT(1)    NOT NULL DEFAULT 1,
    PRIMARY KEY (tm_id),
    UNIQUE KEY uq_trip_user (trip_id, user_id),
    FOREIGN KEY (trip_id)  REFERENCES trips(trip_id) ON DELETE CASCADE,
    FOREIGN KEY (user_id)  REFERENCES users(user_id)
);
-- ─────────────────────────────────────────────
--  Indexes (optional — skip errors if they already exist)
-- ─────────────────────────────────────────────
-- Note: run manually if needed; not required for app functionality.
