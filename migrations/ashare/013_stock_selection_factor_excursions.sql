ALTER TABLE model.stock_selection_factor_result
  ADD COLUMN IF NOT EXISTS average_mfe NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS average_mae NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS worst_decile_excess_return NUMERIC(14, 8);
