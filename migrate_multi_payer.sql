-- Run once on existing databases to support multiple payers per expense.
USE splitmate;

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

-- Add columns if missing (safe for re-run)
SET @col := (SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA='splitmate' AND TABLE_NAME='expenses' AND COLUMN_NAME='num_splits');
SET @sql := IF(@col=0, 'ALTER TABLE expenses ADD COLUMN num_splits INT NOT NULL DEFAULT 1', 'SELECT 1');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

SET @col := (SELECT COUNT(*) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA='splitmate' AND TABLE_NAME='expense_splits' AND COLUMN_NAME='creditor_id');
SET @sql := IF(@col=0, 'ALTER TABLE expense_splits ADD COLUMN creditor_id INT NULL, ADD FOREIGN KEY (creditor_id) REFERENCES users(user_id)', 'SELECT 1');
PREPARE s FROM @sql; EXECUTE s; DEALLOCATE PREPARE s;

-- Backfill expense_payers from legacy paid_by
INSERT IGNORE INTO expense_payers (expense_id, user_id, amount)
SELECT e.expense_id, e.paid_by, e.amount
  FROM expenses e
 WHERE NOT EXISTS (SELECT 1 FROM expense_payers ep WHERE ep.expense_id = e.expense_id);

-- Backfill creditor_id on existing splits
UPDATE expense_splits es
  JOIN expenses e ON es.expense_id = e.expense_id
   SET es.creditor_id = e.paid_by
 WHERE es.creditor_id IS NULL;

UPDATE expenses e
   SET e.num_splits = (
     SELECT COUNT(*) FROM expense_splits es WHERE es.expense_id = e.expense_id
   )
 WHERE e.num_splits = 1;
