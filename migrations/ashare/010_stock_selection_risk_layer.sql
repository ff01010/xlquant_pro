ALTER TABLE model.stock_selection_result
  ADD COLUMN IF NOT EXISTS risk_level TEXT CHECK (risk_level IN ('NORMAL', 'ELEVATED', 'HIGH')),
  ADD COLUMN IF NOT EXISTS risk_flags JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE INDEX IF NOT EXISTS idx_stock_selection_result_risk_rank
  ON model.stock_selection_result (run_id, risk_level, rank)
  WHERE candidate;
