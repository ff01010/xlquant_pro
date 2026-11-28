CREATE TABLE IF NOT EXISTS market.stock_instrument_period (
  instrument_id TEXT PRIMARY KEY,
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  listing_date DATE NOT NULL,
  delist_date DATE,
  suspension_date DATE,
  lifecycle_status TEXT NOT NULL,
  identity_source TEXT NOT NULL,
  universe_coverage TEXT NOT NULL,
  data_source TEXT NOT NULL,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (stock_code, listing_date),
  CHECK (delist_date IS NULL OR delist_date >= listing_date),
  CHECK (lifecycle_status IN ('active', 'delisted', 'suspended'))
);

CREATE INDEX IF NOT EXISTS idx_stock_instrument_period_dates
  ON market.stock_instrument_period (stock_code, listing_date, delist_date, suspension_date);

INSERT INTO market.stock_instrument_period (
  instrument_id, stock_code, listing_date, delist_date, suspension_date,
  lifecycle_status, identity_source, universe_coverage, data_source, synced_at
)
SELECT
  lifecycle.stock_code || '@' || to_char(lifecycle.listing_date, 'YYYYMMDD'),
  lifecycle.stock_code,
  lifecycle.listing_date,
  lifecycle.delist_date,
  lifecycle.suspension_date,
  lifecycle.lifecycle_status,
  'stock_code_listing_date',
  lifecycle.universe_coverage,
  lifecycle.data_source,
  lifecycle.synced_at
FROM market.stock_lifecycle_period AS lifecycle
ON CONFLICT (stock_code, listing_date) DO NOTHING;
