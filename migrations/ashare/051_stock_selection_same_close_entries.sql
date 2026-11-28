ALTER TABLE model.stock_selection_simulated_entry
  ADD COLUMN IF NOT EXISTS entry_price_basis TEXT;

UPDATE model.stock_selection_simulated_entry
SET entry_price_basis='next_open'
WHERE entry_price_basis IS NULL;

ALTER TABLE model.stock_selection_simulated_entry
  ALTER COLUMN entry_price_basis SET DEFAULT 'next_open',
  ALTER COLUMN entry_price_basis SET NOT NULL;

ALTER TABLE model.stock_selection_simulated_entry
  DROP CONSTRAINT IF EXISTS stock_selection_simulated_entry_entry_price_basis_check;

ALTER TABLE model.stock_selection_simulated_entry
  ADD CONSTRAINT stock_selection_simulated_entry_entry_price_basis_check
  CHECK (entry_price_basis IN ('next_open', 'same_close'));

ALTER TABLE model.stock_selection_simulated_entry
  DROP CONSTRAINT IF EXISTS stock_selection_simulated_entry_entry_rule_check;

ALTER TABLE model.stock_selection_simulated_entry
  ADD CONSTRAINT stock_selection_simulated_entry_entry_rule_check
  CHECK (entry_rule IN (
    'candidate_next_open',
    'breakout_next_open',
    'pullback_next_open',
    'breakout_retest',
    'breakout_same_close',
    'pullback_same_close',
    'breakout_retest_same_close'
  ));

CREATE INDEX IF NOT EXISTS idx_stock_selection_simulated_entry_current
  ON model.stock_selection_simulated_entry
  (entry_price_basis, status, trigger_date DESC, stock_code);
