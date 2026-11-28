CREATE TABLE IF NOT EXISTS model.triple_volume_research_run (
  research_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  strategy_version TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  observation_start DATE NOT NULL,
  observation_end DATE NOT NULL,
  parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
  summary JSONB NOT NULL DEFAULT '{}'::jsonb,
  started_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TIMESTAMPTZ,
  failure_reason TEXT
);

CREATE TABLE IF NOT EXISTS model.triple_volume_research_outcome (
  research_run_id UUID NOT NULL REFERENCES model.triple_volume_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  stock_code TEXT NOT NULL,
  signal_date DATE NOT NULL,
  horizon_days SMALLINT NOT NULL,
  entry_legs JSONB NOT NULL DEFAULT '[]'::jsonb,
  invested_ratio NUMERIC(8, 6) NOT NULL DEFAULT 0,
  exit_date DATE,
  exit_reason TEXT,
  strategy_return NUMERIC(16, 10),
  benchmark_return NUMERIC(16, 10),
  excess_return NUMERIC(16, 10),
  mfe NUMERIC(16, 10),
  mae NUMERIC(16, 10),
  status TEXT NOT NULL CHECK (status IN ('completed', 'skipped', 'pending')),
  unavailable_reason TEXT,
  PRIMARY KEY (research_run_id, variant_key, stock_code, signal_date, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_triple_volume_outcome_signal
  ON model.triple_volume_research_outcome (research_run_id, signal_date, variant_key);

CREATE TABLE IF NOT EXISTS model.triple_volume_research_summary (
  research_run_id UUID NOT NULL REFERENCES model.triple_volume_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL,
  window_key TEXT NOT NULL,
  signal_count INTEGER NOT NULL,
  completed_count INTEGER NOT NULL,
  average_invested_ratio NUMERIC(16, 10),
  average_return NUMERIC(16, 10),
  win_rate NUMERIC(16, 10),
  average_benchmark_return NUMERIC(16, 10),
  average_excess_return NUMERIC(16, 10),
  average_mfe NUMERIC(16, 10),
  average_mae NUMERIC(16, 10),
  PRIMARY KEY (research_run_id, variant_key, horizon_days, window_key)
);
