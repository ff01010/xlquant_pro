CREATE TABLE IF NOT EXISTS market.stock_st_period (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  status TEXT NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE,
  is_open_ended BOOLEAN NOT NULL DEFAULT FALSE,
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, status, start_date),
  CHECK ((is_open_ended AND end_date IS NULL) OR (NOT is_open_ended AND end_date >= start_date))
);

CREATE INDEX IF NOT EXISTS idx_stock_st_period_lookup
  ON market.stock_st_period (stock_code, start_date, end_date);

CREATE INDEX IF NOT EXISTS idx_stock_st_period_open
  ON market.stock_st_period (stock_code)
  WHERE is_open_ended;
