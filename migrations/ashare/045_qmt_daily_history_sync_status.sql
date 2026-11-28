CREATE TABLE IF NOT EXISTS market.stock_daily_history_sync_status (
  stock_code TEXT PRIMARY KEY REFERENCES market.dim_stock (stock_code),
  requested_start DATE NOT NULL,
  requested_end DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('completed', 'failed')),
  record_count INTEGER NOT NULL DEFAULT 0 CHECK (record_count >= 0),
  first_trade_date DATE,
  last_trade_date DATE,
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  failure_reason TEXT,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CHECK (requested_end >= requested_start),
  CHECK (
    (status = 'completed' AND failure_reason IS NULL)
    OR status = 'failed'
  )
);

CREATE INDEX IF NOT EXISTS idx_stock_daily_history_sync_status
  ON market.stock_daily_history_sync_status (status, synced_at DESC);
