ALTER TABLE model.stock_selection_simulated_entry
  ADD COLUMN IF NOT EXISTS strategy_valid BOOLEAN NOT NULL DEFAULT TRUE,
  ADD COLUMN IF NOT EXISTS strategy_validation_reason TEXT,
  ADD COLUMN IF NOT EXISTS strategy_validated_version TEXT,
  ADD COLUMN IF NOT EXISTS strategy_validated_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_stock_selection_simulated_entry_strategy_valid
  ON model.stock_selection_simulated_entry
  (strategy_valid, entry_price_basis, status, trigger_date DESC);
