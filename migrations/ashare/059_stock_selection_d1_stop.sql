ALTER TABLE model.stock_selection_simulated_entry
  ADD COLUMN IF NOT EXISTS exit_policy_version TEXT,
  ADD COLUMN IF NOT EXISTS exit_policy_applied_at TIMESTAMPTZ;

ALTER TABLE model.stock_selection_simulated_outcome
  ADD COLUMN IF NOT EXISTS exit_reason TEXT;

ALTER TABLE model.stock_selection_simulated_outcome
  DROP CONSTRAINT IF EXISTS stock_selection_simulated_outcome_exit_reason_check;

ALTER TABLE model.stock_selection_simulated_outcome
  ADD CONSTRAINT stock_selection_simulated_outcome_exit_reason_check
  CHECK (exit_reason IS NULL OR exit_reason IN (
    'fixed_horizon', 'd1_gap_stop', 'd1_touch_stop'
  ));

CREATE INDEX IF NOT EXISTS idx_stock_selection_simulated_entry_exit_policy
  ON model.stock_selection_simulated_entry
  (exit_policy_version, entry_date)
  WHERE status='entered' AND entry_price_basis='same_close' AND strategy_valid;
