CREATE TABLE IF NOT EXISTS market.stock_adjustment_factor_daily (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  trade_date DATE NOT NULL,
  cumulative_dr NUMERIC(30, 16) NOT NULL CHECK (cumulative_dr > 0),
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_adjustment_factor_daily_date
  ON market.stock_adjustment_factor_daily (trade_date, stock_code);
