CREATE TABLE IF NOT EXISTS model.stock_selection_signal_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  signal_status TEXT NOT NULL CHECK (signal_status IN ('BREAKOUT', 'PULLBACK', 'WAIT')),
  risk_level TEXT NOT NULL CHECK (risk_level IN ('NORMAL', 'ELEVATED', 'HIGH')),
  risk_flags JSONB NOT NULL DEFAULT '[]'::jsonb,
  rs_percentile NUMERIC(14, 8) NOT NULL,
  slope20_5 NUMERIC(14, 8) NOT NULL,
  slope60_20 NUMERIC(14, 8) NOT NULL,
  slope120_20 NUMERIC(14, 8) NOT NULL,
  near60 NUMERIC(14, 8) NOT NULL,
  near120 NUMERIC(14, 8) NOT NULL,
  atr_ratio NUMERIC(14, 8) NOT NULL,
  max_drawdown60 NUMERIC(14, 8) NOT NULL,
  amount20 NUMERIC(22, 4) NOT NULL,
  breakout_volume_ratio NUMERIC(14, 8) NOT NULL,
  pullback_volume_ratio NUMERIC(14, 8) NOT NULL,
  max_return_10d_30d NUMERIC(14, 8) NOT NULL,
  universe_definition TEXT NOT NULL,
  data_quality_status TEXT NOT NULL,
  PRIMARY KEY (research_run_id, stock_code, signal_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_signal_observation_summary
  ON model.stock_selection_signal_observation (research_run_id, signal_status, signal_date);

CREATE TABLE IF NOT EXISTS model.stock_selection_signal_outcome (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  signal_status TEXT NOT NULL CHECK (signal_status IN ('BREAKOUT', 'PULLBACK', 'WAIT')),
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  entry_date DATE,
  exit_date DATE,
  entry_price NUMERIC(18, 6),
  exit_price NUMERIC(18, 6),
  stock_return NUMERIC(14, 8),
  benchmark_return NUMERIC(14, 8),
  excess_return NUMERIC(14, 8),
  mfe NUMERIC(14, 8),
  mae NUMERIC(14, 8),
  status TEXT NOT NULL CHECK (status IN ('completed', 'pending', 'skipped')),
  unavailable_reason TEXT,
  PRIMARY KEY (research_run_id, stock_code, signal_date, horizon_days),
  FOREIGN KEY (research_run_id, stock_code, signal_date)
    REFERENCES model.stock_selection_signal_observation (research_run_id, stock_code, signal_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_signal_outcome_summary
  ON model.stock_selection_signal_outcome
  (research_run_id, signal_status, horizon_days, status);
