CREATE TABLE IF NOT EXISTS model.stock_selection_parameter_platform_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  factor_key TEXT NOT NULL,
  threshold NUMERIC(14, 8) NOT NULL,
  fold_key TEXT NOT NULL,
  sample_count INTEGER NOT NULL,
  average_excess_return NUMERIC(14, 8),
  median_excess_return NUMERIC(14, 8),
  excess_win_rate NUMERIC(14, 8),
  worst_decile_excess_return NUMERIC(14, 8),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (research_run_id, factor_key, threshold, fold_key)
);
