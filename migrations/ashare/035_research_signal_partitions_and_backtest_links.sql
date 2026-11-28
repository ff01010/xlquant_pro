CREATE TABLE IF NOT EXISTS model.research_signal_partition (
  signal_dataset_id UUID NOT NULL REFERENCES model.research_signal_dataset (signal_dataset_id) ON DELETE CASCADE,
  partition_key TEXT NOT NULL,
  instrument TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  coverage_start TIMESTAMPTZ NOT NULL,
  coverage_end TIMESTAMPTZ NOT NULL,
  storage_type TEXT NOT NULL DEFAULT 'database' CHECK (storage_type IN ('database', 'object')),
  locator TEXT NOT NULL,
  content_hash CHAR(64) NOT NULL,
  row_count INTEGER NOT NULL CHECK (row_count >= 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (signal_dataset_id, partition_key),
  CHECK (coverage_start <= coverage_end)
);

CREATE INDEX IF NOT EXISTS idx_research_signal_partition_range
  ON model.research_signal_partition (signal_dataset_id, instrument, timeframe, coverage_start, coverage_end);

CREATE TABLE IF NOT EXISTS model.research_backtest_link (
  backtest_run_id UUID PRIMARY KEY,
  signal_dataset_id UUID NOT NULL REFERENCES model.research_signal_dataset (signal_dataset_id),
  signal_dataset_version INTEGER NOT NULL CHECK (signal_dataset_version > 0),
  snapshot_hash CHAR(64) NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled')),
  performance_summary JSONB NOT NULL DEFAULT '{}'::jsonb,
  linked_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
