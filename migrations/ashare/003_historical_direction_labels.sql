CREATE TABLE IF NOT EXISTS model.historical_direction_label_runs (
  run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id VARCHAR(255) NOT NULL,
  run_name VARCHAR(120) NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  universe_snapshot JSONB NOT NULL,
  model_version VARCHAR(120) NOT NULL,
  prompt_version VARCHAR(64) NOT NULL,
  regime_rule_version VARCHAR(64) NOT NULL DEFAULT 'minute-pivot-v1',
  status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed', 'cancelled')),
  error_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_historical_direction_runs_user
  ON model.historical_direction_label_runs (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS model.historical_direction_labels (
  label_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_id UUID NOT NULL REFERENCES model.historical_direction_label_runs(run_id) ON DELETE CASCADE,
  symbol VARCHAR(24) NOT NULL,
  prediction_date DATE NOT NULL,
  target_date DATE NOT NULL,
  predicted_regime VARCHAR(8) CHECK (predicted_regime IN ('TREND', 'RANGE')),
  predicted_direction VARCHAR(4) CHECK (predicted_direction IN ('UP', 'DOWN')),
  predicted_label VARCHAR(16) CHECK (predicted_label IN ('TREND_UP', 'TREND_DOWN', 'RANGE_UP', 'RANGE_DOWN')),
  confidence VARCHAR(8) CHECK (confidence IN ('low', 'medium', 'high')),
  evidence JSONB,
  input_snapshot JSONB,
  actual_open NUMERIC,
  actual_close NUMERIC,
  actual_regime VARCHAR(8) CHECK (actual_regime IN ('TREND', 'RANGE')),
  actual_direction VARCHAR(4) CHECK (actual_direction IN ('UP', 'DOWN')),
  actual_label VARCHAR(16) CHECK (actual_label IN ('TREND_UP', 'TREND_DOWN', 'RANGE_UP', 'RANGE_DOWN')),
  is_correct BOOLEAN,
  status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed', 'unresolved')),
  unresolved_reason TEXT,
  retry_count INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (run_id, symbol, prediction_date)
);

CREATE INDEX IF NOT EXISTS idx_historical_direction_labels_run
  ON model.historical_direction_labels (run_id, status, prediction_date, symbol);
