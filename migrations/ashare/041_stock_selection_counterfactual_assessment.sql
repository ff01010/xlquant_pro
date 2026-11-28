CREATE TABLE IF NOT EXISTS model.stock_selection_counterfactual_assessment (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  baseline_completed_count INTEGER NOT NULL,
  candidate_completed_count INTEGER NOT NULL,
  positive_window_count SMALLINT NOT NULL,
  test_window_count SMALLINT NOT NULL,
  average_net_return_delta NUMERIC(14, 8),
  average_excess_return_delta NUMERIC(14, 8),
  net_win_rate_delta NUMERIC(14, 8),
  average_mae_delta NUMERIC(14, 8),
  worst_decile_net_return_delta NUMERIC(14, 8),
  assessment_status TEXT NOT NULL CHECK (assessment_status IN ('正式参数', '证据不足', '未通过', '建议人工复核')),
  assessment_reason TEXT NOT NULL,
  PRIMARY KEY (research_run_id, variant_key, horizon_days)
);
