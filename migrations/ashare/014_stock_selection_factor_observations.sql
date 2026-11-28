CREATE TABLE IF NOT EXISTS model.stock_selection_factor_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  factor_key TEXT NOT NULL,
  bucket_label TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  excess_return NUMERIC(14, 8) NOT NULL,
  mfe NUMERIC(14, 8) NOT NULL,
  mae NUMERIC(14, 8) NOT NULL,
  PRIMARY KEY (research_run_id, stock_code, signal_date, factor_key, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_factor_observation_summary
  ON model.stock_selection_factor_observation (research_run_id, factor_key, bucket_label, horizon_days);
