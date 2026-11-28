CREATE TABLE IF NOT EXISTS model.stock_selection_entry_parameter_outcome (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  entry_variant_key TEXT NOT NULL,
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  signal_status TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  trigger_date DATE,
  entry_date DATE,
  exit_date DATE,
  entry_price NUMERIC(18, 6),
  exit_price NUMERIC(18, 6),
  net_return NUMERIC(14, 8),
  benchmark_return NUMERIC(14, 8),
  excess_return NUMERIC(14, 8),
  mfe NUMERIC(14, 8),
  mae NUMERIC(14, 8),
  max_holding_drawdown NUMERIC(14, 8),
  status TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'skipped', 'untriggered')),
  unavailable_reason TEXT,
  PRIMARY KEY (research_run_id, entry_variant_key, stock_code, signal_date, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_entry_parameter_outcome_window
  ON model.stock_selection_entry_parameter_outcome
    (research_run_id, entry_variant_key, horizon_days, status);

CREATE TABLE IF NOT EXISTS model.stock_selection_entry_parameter_window_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  entry_variant_key TEXT NOT NULL,
  fold_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  eligible_count INTEGER NOT NULL,
  triggered_count INTEGER NOT NULL,
  completed_count INTEGER NOT NULL,
  skipped_count INTEGER NOT NULL,
  untriggered_count INTEGER NOT NULL,
  average_net_return NUMERIC(14, 8),
  median_net_return NUMERIC(14, 8),
  net_win_rate NUMERIC(14, 8),
  average_excess_return NUMERIC(14, 8),
  worst_decile_net_return NUMERIC(14, 8),
  average_mfe NUMERIC(14, 8),
  average_mae NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, entry_variant_key, fold_key, horizon_days)
);

CREATE TABLE IF NOT EXISTS model.stock_selection_entry_parameter_assessment (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  entry_variant_key TEXT NOT NULL,
  baseline_variant_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  baseline_completed_count INTEGER NOT NULL,
  candidate_completed_count INTEGER NOT NULL,
  positive_window_count INTEGER NOT NULL,
  test_window_count INTEGER NOT NULL,
  average_excess_return_delta NUMERIC(14, 8),
  net_win_rate_delta NUMERIC(14, 8),
  average_mae_delta NUMERIC(14, 8),
  assessment_status TEXT NOT NULL CHECK (assessment_status IN ('观察基准', '建议人工复核', '证据不足', '未通过')),
  assessment_reason TEXT NOT NULL,
  PRIMARY KEY (research_run_id, entry_variant_key, horizon_days)
);
