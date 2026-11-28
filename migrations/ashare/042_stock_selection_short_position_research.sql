CREATE TABLE IF NOT EXISTS model.stock_selection_short_position_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  source_research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  near_high5 NUMERIC(14, 8),
  near_high10 NUMERIC(14, 8),
  near_high20 NUMERIC(14, 8),
  distance_ma20 NUMERIC(14, 8),
  ma20_slope5 NUMERIC(14, 8),
  return5 NUMERIC(14, 8),
  return10 NUMERIC(14, 8),
  return20 NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, stock_code, signal_date)
);

CREATE TABLE IF NOT EXISTS model.stock_selection_short_position_window_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  factor_key TEXT NOT NULL,
  bucket_label TEXT NOT NULL,
  fold_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  completed_count INTEGER NOT NULL,
  average_net_return NUMERIC(14, 8),
  net_win_rate NUMERIC(14, 8),
  average_excess_return NUMERIC(14, 8),
  average_mfe NUMERIC(14, 8),
  average_mae NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, factor_key, bucket_label, fold_key, horizon_days)
);
