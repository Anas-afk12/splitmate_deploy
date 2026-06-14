CREATE INDEX idx_expenses_group ON expenses(group_id);
CREATE INDEX idx_expenses_paid_by ON expenses(paid_by);
CREATE INDEX idx_splits_expense ON expense_splits(expense_id);
CREATE INDEX idx_splits_user ON expense_splits(user_id);
CREATE INDEX idx_splits_settled ON expense_splits(is_settled);
CREATE INDEX idx_settlements_group ON settlements(group_id);
CREATE INDEX idx_trips_group ON trips(group_id);
CREATE INDEX idx_gm_user ON group_members(user_id);
