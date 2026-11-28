CREATE TABLE IF NOT EXISTS market.stock_st_daily (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  trade_date DATE NOT NULL,
  statuses TEXT[] NOT NULL,
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_st_daily_trade_date
  ON market.stock_st_daily (trade_date, stock_code);
