CREATE TABLE IF NOT EXISTS model.agent_trend_forecast_assessments (
  assessment_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id VARCHAR(255) NOT NULL,
  symbol VARCHAR(24) NOT NULL,
  target_date DATE NOT NULL,
  run_slot VARCHAR(16) NOT NULL,
  source_task_id VARCHAR(128),
  data_cutoff TEXT,
  source_snapshot JSONB,
  conclusion JSONB,
  status VARCHAR(20) NOT NULL CHECK (status IN ('completed', 'unavailable')),
  error_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_agent_forecast_assessment_source
  ON model.agent_trend_forecast_assessments (user_id, source_task_id)
  WHERE source_task_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_agent_forecast_assessment_latest
  ON model.agent_trend_forecast_assessments (user_id, symbol, run_slot, created_at DESC);
