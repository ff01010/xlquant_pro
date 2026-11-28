ALTER TABLE model.stock_selection_factor_result
  ADD COLUMN IF NOT EXISTS average_stock_return NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS median_stock_return NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS stock_win_rate NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS pending_count INTEGER NOT NULL DEFAULT 0,
  ADD COLUMN IF NOT EXISTS skipped_count INTEGER NOT NULL DEFAULT 0;
