ALTER TABLE model.stock_selection_factor_observation
  ADD COLUMN IF NOT EXISTS stock_return NUMERIC(14, 8),
  ADD COLUMN IF NOT EXISTS benchmark_return NUMERIC(14, 8);

CREATE TABLE IF NOT EXISTS model.stock_selection_rs_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  trade_date DATE NOT NULL,
  stock_return60 NUMERIC(14, 8) NOT NULL,
  index_return60 NUMERIC(14, 8) NOT NULL,
  rs60 NUMERIC(14, 8) NOT NULL,
  rs_percentile NUMERIC(14, 8) NOT NULL,
  PRIMARY KEY (research_run_id, stock_code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_rs_observation_lookup
  ON model.stock_selection_rs_observation (research_run_id, trade_date, rs_percentile);
