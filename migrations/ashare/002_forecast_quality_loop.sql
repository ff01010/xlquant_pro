ALTER TABLE model.agent_trend_forecast_assessments
  ADD COLUMN IF NOT EXISTS reference_price NUMERIC,
  ADD COLUMN IF NOT EXISTS reference_date DATE,
  ADD COLUMN IF NOT EXISTS reference_source TEXT;

CREATE TABLE IF NOT EXISTS model.forecast_evaluations (
  evaluation_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  assessment_id UUID NOT NULL UNIQUE REFERENCES model.agent_trend_forecast_assessments(assessment_id),
  user_id VARCHAR(255) NOT NULL,
  symbol VARCHAR(24) NOT NULL,
  target_date DATE NOT NULL,
  run_slot VARCHAR(16) NOT NULL,
  predicted_label VARCHAR(16) NOT NULL CHECK (predicted_label IN ('bull', 'range', 'bear')),
  reference_date DATE,
  reference_price NUMERIC,
  settled_date DATE,
  settled_price NUMERIC,
  realized_return NUMERIC,
  volatility NUMERIC,
  threshold NUMERIC,
  actual_label VARCHAR(16) CHECK (actual_label IN ('bull', 'range', 'bear')),
  is_correct BOOLEAN,
  status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'settled', 'unresolved')),
  unresolved_reason TEXT,
  evaluated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_forecast_evaluations_dashboard
  ON model.forecast_evaluations (user_id, run_slot, status, settled_date DESC);

CREATE TABLE IF NOT EXISTS model.forecast_failure_attributions (
  attribution_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  evaluation_id UUID NOT NULL UNIQUE REFERENCES model.forecast_evaluations(evaluation_id),
  user_id VARCHAR(255) NOT NULL,
  symbol VARCHAR(24) NOT NULL,
  run_slot VARCHAR(16) NOT NULL,
  target_date DATE NOT NULL,
  status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'completed', 'unavailable')),
  analysis JSONB,
  prompt_version VARCHAR(64),
  model_name TEXT,
  error_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_forecast_failure_attributions_pending
  ON model.forecast_failure_attributions (status, created_at ASC);

CREATE TABLE IF NOT EXISTS model.forecast_prompt_policies (
  policy_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  run_slot VARCHAR(16) NOT NULL,
  status VARCHAR(16) NOT NULL CHECK (status IN ('active', 'superseded', 'unavailable')),
  policy JSONB NOT NULL,
  source_evaluation_count INTEGER NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_forecast_prompt_policies_active
  ON model.forecast_prompt_policies (run_slot, created_at DESC)
  WHERE status = 'active';
