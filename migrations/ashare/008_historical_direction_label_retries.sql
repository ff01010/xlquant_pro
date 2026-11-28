ALTER TABLE model.historical_direction_labels
  ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMPTZ;

CREATE INDEX IF NOT EXISTS idx_historical_direction_labels_retry
  ON model.historical_direction_labels (run_id, status, next_retry_at)
  WHERE status = 'pending';
