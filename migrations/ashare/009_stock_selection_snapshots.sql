CREATE TABLE IF NOT EXISTS model.stock_selection_run (
  run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  strategy_key TEXT NOT NULL,
  strategy_version TEXT NOT NULL,
  trade_date DATE NOT NULL,
  attempt_no INTEGER NOT NULL CHECK (attempt_no > 0),
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed', 'skipped')),
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  input_health JSONB NOT NULL DEFAULT '{}'::jsonb,
  parameters JSONB NOT NULL DEFAULT '{}'::jsonb,
  universe_count INTEGER NOT NULL DEFAULT 0,
  eligible_count INTEGER NOT NULL DEFAULT 0,
  candidate_count INTEGER NOT NULL DEFAULT 0,
  failure_reason TEXT
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_selection_run_attempt
  ON model.stock_selection_run (strategy_key, strategy_version, trade_date, attempt_no);

CREATE UNIQUE INDEX IF NOT EXISTS idx_stock_selection_run_completed
  ON model.stock_selection_run (strategy_key, strategy_version, trade_date)
  WHERE status = 'completed';

CREATE INDEX IF NOT EXISTS idx_stock_selection_run_history
  ON model.stock_selection_run (strategy_key, trade_date DESC, started_at DESC);

CREATE TABLE IF NOT EXISTS model.stock_selection_result (
  run_id UUID NOT NULL REFERENCES model.stock_selection_run (run_id),
  stock_code TEXT NOT NULL,
  eligible BOOLEAN NOT NULL,
  candidate BOOLEAN NOT NULL,
  exclusion_reasons JSONB NOT NULL DEFAULT '[]'::jsonb,
  signal_status TEXT CHECK (signal_status IN ('BREAKOUT', 'PULLBACK', 'WAIT')),
  total_score NUMERIC(5, 1),
  rank INTEGER,
  score_breakdown JSONB NOT NULL DEFAULT '{}'::jsonb,
  metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
  industry_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, stock_code),
  CHECK (NOT candidate OR eligible),
  CHECK (NOT candidate OR total_score IS NOT NULL),
  CHECK (NOT candidate OR rank IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_result_rank
  ON model.stock_selection_result (run_id, candidate, rank)
  WHERE candidate;

CREATE INDEX IF NOT EXISTS idx_stock_selection_result_stock
  ON model.stock_selection_result (stock_code, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_stock_selection_result_signal
  ON model.stock_selection_result (signal_status)
  WHERE signal_status IS NOT NULL;
