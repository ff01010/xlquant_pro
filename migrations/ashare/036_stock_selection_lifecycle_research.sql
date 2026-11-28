CREATE TABLE IF NOT EXISTS model.stock_selection_lifecycle_observation (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  source_date DATE NOT NULL,
  trade_date DATE NOT NULL,
  initial_signal_status TEXT NOT NULL CHECK (initial_signal_status IN ('WAIT', 'PULLBACK')),
  age_days SMALLINT NOT NULL CHECK (age_days BETWEEN 1 AND 15),
  state TEXT NOT NULL CHECK (state IN ('WAIT', 'BREAKOUT', 'FAILED')),
  metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (research_run_id, stock_code, source_date, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_lifecycle_observation_lookup
  ON model.stock_selection_lifecycle_observation (research_run_id, source_date, state, age_days);

CREATE TABLE IF NOT EXISTS model.stock_selection_lifecycle_outcome (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  source_date DATE NOT NULL,
  initial_signal_status TEXT NOT NULL CHECK (initial_signal_status IN ('WAIT', 'PULLBACK')),
  event_type TEXT NOT NULL CHECK (event_type IN ('BREAKOUT', 'FAILED', 'EXPIRED', 'PENDING')),
  event_date DATE,
  days_to_event SMALLINT,
  source_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  r3 NUMERIC(14, 8),
  r5 NUMERIC(14, 8),
  r10 NUMERIC(14, 8),
  mfe10 NUMERIC(14, 8),
  mae10 NUMERIC(14, 8),
  outcome_status TEXT NOT NULL CHECK (outcome_status IN ('completed', 'pending', 'skipped')),
  unavailable_reason TEXT,
  PRIMARY KEY (research_run_id, stock_code, source_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_lifecycle_outcome_summary
  ON model.stock_selection_lifecycle_outcome (research_run_id, event_type, days_to_event);

CREATE TABLE IF NOT EXISTS model.stock_selection_lifecycle_factor_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  factor_key TEXT NOT NULL,
  bucket_label TEXT NOT NULL,
  sample_count INTEGER NOT NULL,
  breakout_count INTEGER NOT NULL,
  failed_count INTEGER NOT NULL,
  expired_count INTEGER NOT NULL,
  breakout_rate NUMERIC(14, 8),
  average_days_to_breakout NUMERIC(14, 8),
  average_r3 NUMERIC(14, 8),
  average_r5 NUMERIC(14, 8),
  average_r10 NUMERIC(14, 8),
  average_mfe10 NUMERIC(14, 8),
  average_mae10 NUMERIC(14, 8),
  PRIMARY KEY (research_run_id, factor_key, bucket_label)
);
