ALTER TABLE market.stock_lifecycle_period
  ADD COLUMN IF NOT EXISTS lifecycle_status TEXT NOT NULL DEFAULT 'active',
  ADD COLUMN IF NOT EXISTS suspension_date DATE NULL,
  ADD COLUMN IF NOT EXISTS source_event_field TEXT NULL;

ALTER TABLE market.stock_lifecycle_period
  DROP CONSTRAINT IF EXISTS stock_lifecycle_period_status_check;

ALTER TABLE market.stock_lifecycle_period
  ADD CONSTRAINT stock_lifecycle_period_status_check
  CHECK (lifecycle_status IN ('active', 'delisted', 'suspended'));

CREATE INDEX IF NOT EXISTS idx_stock_lifecycle_period_status
  ON market.stock_lifecycle_period (lifecycle_status, listing_date, delist_date, suspension_date);
