ALTER TABLE model.agent_trend_forecast_assessments
  ADD COLUMN IF NOT EXISTS label_schema_version VARCHAR(64) NOT NULL DEFAULT 'daily_direction_v1';

ALTER TABLE model.forecast_evaluations
  ADD COLUMN IF NOT EXISTS label_schema_version VARCHAR(64) NOT NULL DEFAULT 'daily_direction_v1';

ALTER TABLE model.forecast_failure_attributions
  ADD COLUMN IF NOT EXISTS label_schema_version VARCHAR(64) NOT NULL DEFAULT 'daily_direction_v1';

ALTER TABLE model.forecast_prompt_policies
  ADD COLUMN IF NOT EXISTS label_schema_version VARCHAR(64) NOT NULL DEFAULT 'daily_direction_v1';

CREATE INDEX IF NOT EXISTS idx_forecast_evaluations_schema_dashboard
  ON model.forecast_evaluations (user_id, label_schema_version, run_slot, status, settled_date DESC);

CREATE INDEX IF NOT EXISTS idx_forecast_attributions_schema_dashboard
  ON model.forecast_failure_attributions (user_id, label_schema_version, status, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_forecast_prompt_policies_schema_active
  ON model.forecast_prompt_policies (run_slot, label_schema_version, created_at DESC)
  WHERE status = 'active';
