CREATE TABLE IF NOT EXISTS model.stock_selection_watch (
  watch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  stock_code TEXT NOT NULL UNIQUE REFERENCES market.dim_stock (stock_code),
  source_run_id UUID NOT NULL REFERENCES model.stock_selection_run (run_id),
  source_date DATE NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('WAIT', 'BREAKOUT')),
  state_date DATE NOT NULL,
  last_candidate_date DATE NOT NULL,
  breakout_date DATE,
  breakout_level NUMERIC(18, 4),
  expire_date DATE NOT NULL,
  latest_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CHECK (
    (state = 'WAIT' AND breakout_date IS NULL AND breakout_level IS NULL)
    OR (state = 'BREAKOUT' AND breakout_date IS NOT NULL AND breakout_level IS NOT NULL)
  )
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_watch_state_expire
  ON model.stock_selection_watch (state, expire_date, stock_code);

CREATE TABLE IF NOT EXISTS model.stock_selection_watch_history (
  history_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  watch_id UUID NOT NULL UNIQUE,
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  source_run_id UUID NOT NULL REFERENCES model.stock_selection_run (run_id),
  source_date DATE NOT NULL,
  breakout_date DATE,
  breakout_level NUMERIC(18, 4),
  end_date DATE NOT NULL,
  end_reason TEXT NOT NULL CHECK (end_reason IN ('ENTRY', 'FAILED', 'EXPIRED')),
  end_detail TEXT,
  final_snapshot JSONB NOT NULL DEFAULT '{}'::jsonb,
  ended_by TEXT NOT NULL DEFAULT 'system',
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_watch_history_stock
  ON model.stock_selection_watch_history (stock_code, end_date DESC);
