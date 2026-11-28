CREATE TABLE IF NOT EXISTS model.stock_selection_daily_review (
  review_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_run_id UUID NOT NULL UNIQUE REFERENCES model.stock_selection_run (run_id),
  research_run_id UUID NOT NULL UNIQUE REFERENCES model.stock_selection_research_run (research_run_id),
  trade_date DATE NOT NULL UNIQUE,
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  summary JSONB NOT NULL DEFAULT '{}'::jsonb,
  failure_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TIMESTAMPTZ
);

CREATE TABLE IF NOT EXISTS model.stock_selection_research_feature_snapshot (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  stock_code TEXT NOT NULL,
  trade_date DATE NOT NULL,
  base_eligible BOOLEAN NOT NULL,
  baseline_candidate BOOLEAN NOT NULL,
  signal_status TEXT,
  total_score NUMERIC(5, 1),
  risk_level TEXT,
  metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  exclusion_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  PRIMARY KEY (research_run_id, stock_code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_feature_snapshot_lookup
  ON model.stock_selection_research_feature_snapshot (research_run_id, trade_date, baseline_candidate);

CREATE TABLE IF NOT EXISTS model.stock_selection_parameter_variant_signal (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  stock_code TEXT NOT NULL,
  trade_date DATE NOT NULL,
  candidate BOOLEAN NOT NULL,
  signal_status TEXT,
  exclusion_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  PRIMARY KEY (research_run_id, variant_key, stock_code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_variant_signal_summary
  ON model.stock_selection_parameter_variant_signal (research_run_id, variant_key, trade_date, candidate);

CREATE TABLE IF NOT EXISTS model.stock_selection_simulated_entry (
  entry_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  source_run_id UUID NOT NULL REFERENCES model.stock_selection_run (run_id),
  stock_code TEXT NOT NULL,
  entry_rule TEXT NOT NULL CHECK (entry_rule IN (
    'candidate_next_open', 'breakout_next_open', 'pullback_next_open', 'breakout_retest'
  )),
  trigger_date DATE NOT NULL,
  planned_entry_date DATE,
  entry_date DATE,
  entry_price NUMERIC(18, 6),
  entry_cost_rate NUMERIC(12, 8) NOT NULL DEFAULT 0.00080000,
  exit_cost_rate NUMERIC(12, 8) NOT NULL DEFAULT 0.00130000,
  status TEXT NOT NULL CHECK (status IN ('triggered', 'entered', 'skipped', 'untriggered')),
  unavailable_reason TEXT,
  source_context JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  entered_at TIMESTAMPTZ,
  UNIQUE (source_run_id, stock_code, entry_rule)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_simulated_entry_settlement
  ON model.stock_selection_simulated_entry (status, planned_entry_date, trigger_date);

CREATE TABLE IF NOT EXISTS model.stock_selection_simulated_outcome (
  entry_id UUID NOT NULL REFERENCES model.stock_selection_simulated_entry (entry_id),
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  exit_date DATE,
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
  settled_at TIMESTAMPTZ,
  PRIMARY KEY (entry_id, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_simulated_outcome_summary
  ON model.stock_selection_simulated_outcome (horizon_days, status);

CREATE TABLE IF NOT EXISTS model.stock_selection_daily_review_item (
  review_id UUID NOT NULL REFERENCES model.stock_selection_daily_review (review_id),
  stock_code TEXT NOT NULL,
  entry_rule TEXT NOT NULL,
  review_label TEXT NOT NULL,
  facts JSONB NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (review_id, stock_code, entry_rule)
);

CREATE TABLE IF NOT EXISTS model.stock_selection_parameter_decision (
  decision_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  parameter_key TEXT NOT NULL,
  baseline_value JSONB NOT NULL,
  candidate_value JSONB NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('research_candidate', 'insufficient_evidence', 'rejected', 'manual_review', 'approved')),
  decision_reason TEXT NOT NULL,
  decided_by TEXT,
  decided_at TIMESTAMPTZ,
  published_strategy_version TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_parameter_decision_lookup
  ON model.stock_selection_parameter_decision (research_run_id, parameter_key, created_at DESC);
