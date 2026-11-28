CREATE TABLE IF NOT EXISTS market.stock_lifecycle_period (
  stock_code TEXT PRIMARY KEY REFERENCES market.dim_stock(stock_code),
  listing_date DATE NOT NULL,
  delist_date DATE NULL,
  is_open_ended BOOLEAN NOT NULL DEFAULT TRUE,
  universe_coverage TEXT NOT NULL DEFAULT 'current_qmt_universe',
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CHECK (delist_date IS NULL OR delist_date >= listing_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_lifecycle_period_dates
  ON market.stock_lifecycle_period (listing_date, delist_date);
