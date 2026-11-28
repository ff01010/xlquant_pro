CREATE TABLE IF NOT EXISTS market.stock_capital_period (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  effective_date DATE NOT NULL,
  announcement_date DATE NOT NULL,
  available_date DATE GENERATED ALWAYS AS (
    GREATEST(effective_date, announcement_date)
  ) STORED,
  total_capital NUMERIC(24, 4) NOT NULL,
  circulating_capital NUMERIC(24, 4) NOT NULL,
  free_float_capital NUMERIC(24, 4) NOT NULL,
  restricted_circulating_capital NUMERIC(24, 4),
  data_source TEXT NOT NULL,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (stock_code, effective_date, announcement_date, data_source),
  CHECK (total_capital >= 0),
  CHECK (circulating_capital >= 0),
  CHECK (free_float_capital >= 0),
  CHECK (
    restricted_circulating_capital IS NULL
    OR restricted_circulating_capital >= 0
  )
);

ALTER TABLE market.stock_capital_period
  ADD COLUMN IF NOT EXISTS available_date DATE GENERATED ALWAYS AS (
    GREATEST(effective_date, announcement_date)
  ) STORED;

DROP INDEX IF EXISTS market.idx_stock_capital_period_asof;

CREATE INDEX idx_stock_capital_period_asof
  ON market.stock_capital_period (
    stock_code, available_date DESC, announcement_date DESC
  );

CREATE TABLE IF NOT EXISTS market.stock_capital_sync_status (
  stock_code TEXT PRIMARY KEY REFERENCES market.dim_stock (stock_code),
  requested_start DATE NOT NULL,
  requested_end DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('completed', 'failed')),
  record_count INTEGER NOT NULL DEFAULT 0 CHECK (record_count >= 0),
  attempt_count INTEGER NOT NULL DEFAULT 0 CHECK (attempt_count >= 0),
  failure_reason TEXT,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CHECK (requested_end >= requested_start),
  CHECK (
    (status = 'completed' AND failure_reason IS NULL)
    OR status = 'failed'
  )
);
