CREATE TABLE IF NOT EXISTS model.stock_selection_counterfactual_outcome (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  entry_date DATE,
  exit_date DATE,
  entry_price NUMERIC(18, 6),
  exit_price NUMERIC(18, 6),
  gross_return NUMERIC(14, 8),
  net_return NUMERIC(14, 8),
  benchmark_return NUMERIC(14, 8),
  excess_return NUMERIC(14, 8),
  mfe NUMERIC(14, 8),
  mae NUMERIC(14, 8),
  max_holding_drawdown NUMERIC(14, 8),
  status TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'skipped')),
  unavailable_reason TEXT,
  PRIMARY KEY (research_run_id, variant_key, stock_code, signal_date, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_counterfactual_outcome_window
  ON model.stock_selection_counterfactual_outcome (research_run_id, variant_key, horizon_days, status);

CREATE TABLE IF NOT EXISTS model.stock_selection_counterfactual_window_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  fold_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  signal_count INTEGER NOT NULL,
  completed_count INTEGER NOT NULL,
  skipped_count INTEGER NOT NULL,
  average_net_return NUMERIC(14, 8),
  median_net_return NUMERIC(14, 8),
  net_win_rate NUMERIC(14, 8),
  average_excess_return NUMERIC(14, 8),
  excess_win_rate NUMERIC(14, 8),
  worst_decile_net_return NUMERIC(14, 8),
  average_mfe NUMERIC(14, 8),
  average_mae NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, variant_key, fold_key, horizon_days)
);
