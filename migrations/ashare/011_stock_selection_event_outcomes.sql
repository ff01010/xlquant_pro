CREATE TABLE IF NOT EXISTS model.stock_selection_event_outcome (
  run_id UUID NOT NULL REFERENCES model.stock_selection_run (run_id),
  stock_code TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  signal_date DATE NOT NULL,
  entry_date DATE,
  exit_date DATE,
  entry_price NUMERIC(18, 6),
  exit_price NUMERIC(18, 6),
  stock_return NUMERIC(14, 8),
  benchmark_return NUMERIC(14, 8),
  excess_return NUMERIC(14, 8),
  mfe NUMERIC(14, 8),
  mae NUMERIC(14, 8),
  status TEXT NOT NULL CHECK (status IN ('pending', 'completed', 'skipped')),
  unavailable_reason TEXT,
  settled_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (run_id, stock_code, horizon_days),
  CHECK (
    (status = 'completed' AND entry_date IS NOT NULL AND exit_date IS NOT NULL
      AND entry_price IS NOT NULL AND exit_price IS NOT NULL
      AND stock_return IS NOT NULL AND benchmark_return IS NOT NULL
      AND excess_return IS NOT NULL AND mfe IS NOT NULL AND mae IS NOT NULL)
    OR status IN ('pending', 'skipped')
  )
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_event_outcome_status
  ON model.stock_selection_event_outcome (status, horizon_days, signal_date);

CREATE INDEX IF NOT EXISTS idx_stock_selection_event_outcome_run
  ON model.stock_selection_event_outcome (run_id, stock_code);
