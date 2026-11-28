CREATE TABLE IF NOT EXISTS model.stock_selection_simulated_daily_return (
  entry_id UUID NOT NULL REFERENCES model.stock_selection_simulated_entry (entry_id),
  valuation_date DATE NOT NULL,
  holding_days SMALLINT,
  close_price NUMERIC(18, 6),
  gross_return NUMERIC(14, 8),
  net_return NUMERIC(14, 8),
  benchmark_return NUMERIC(14, 8),
  excess_return NUMERIC(14, 8),
  mfe NUMERIC(14, 8),
  mae NUMERIC(14, 8),
  max_holding_drawdown NUMERIC(14, 8),
  status TEXT NOT NULL CHECK (status IN ('available', 'unavailable')),
  unavailable_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  updated_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (entry_id, valuation_date),
  CHECK (holding_days IS NULL OR holding_days > 0)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_daily_return_latest
  ON model.stock_selection_simulated_daily_return (entry_id, valuation_date DESC);

CREATE INDEX IF NOT EXISTS idx_stock_selection_daily_return_status
  ON model.stock_selection_simulated_daily_return (valuation_date, status);
