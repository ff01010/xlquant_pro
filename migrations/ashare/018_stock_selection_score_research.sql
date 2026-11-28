CREATE TABLE IF NOT EXISTS model.stock_selection_score_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  source_research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  total_score NUMERIC(5, 1) NOT NULL,
  score_rank INTEGER NOT NULL CHECK (score_rank > 0),
  trend_score NUMERIC(10, 4) NOT NULL,
  relative_strength_score NUMERIC(10, 4) NOT NULL,
  near_high_score NUMERIC(10, 4) NOT NULL,
  volume_score NUMERIC(10, 4) NOT NULL,
  industry_score NUMERIC(10, 4) NOT NULL,
  stability_score NUMERIC(10, 4) NOT NULL,
  industry_strength NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, stock_code, signal_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_score_observation_rank
  ON model.stock_selection_score_observation (research_run_id, signal_date, score_rank);

CREATE TABLE IF NOT EXISTS model.stock_selection_rank_ic_daily (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  trade_date DATE NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  sample_count INTEGER NOT NULL CHECK (sample_count >= 2),
  rank_ic NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, trade_date, horizon_days)
);

CREATE TABLE IF NOT EXISTS model.stock_selection_rank_ic_summary (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  sample_days INTEGER NOT NULL,
  average_daily_sample NUMERIC(14, 4) NOT NULL,
  average_rank_ic NUMERIC(14, 8),
  median_rank_ic NUMERIC(14, 8),
  positive_rank_ic_rate NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, horizon_days)
);
