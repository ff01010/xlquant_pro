CREATE TABLE IF NOT EXISTS model.historical_direction_label_attributions (
  attribution_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  label_id UUID NOT NULL UNIQUE REFERENCES model.historical_direction_labels(label_id) ON DELETE CASCADE,
  run_id UUID NOT NULL REFERENCES model.historical_direction_label_runs(run_id) ON DELETE CASCADE,
  status VARCHAR(16) NOT NULL CHECK (status IN ('pending', 'running', 'completed', 'failed', 'unresolved')),
  primary_category VARCHAR(40),
  secondary_categories JSONB NOT NULL DEFAULT '[]'::jsonb,
  summary TEXT,
  evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
  recommended_action VARCHAR(32),
  confidence VARCHAR(8) CHECK (confidence IN ('low', 'medium', 'high')),
  analysis_snapshot JSONB NOT NULL,
  model_version VARCHAR(120),
  prompt_version VARCHAR(64),
  retry_count INTEGER NOT NULL DEFAULT 0,
  error_reason TEXT,
  started_at TIMESTAMPTZ,
  completed_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_historical_label_attributions_run_status
  ON model.historical_direction_label_attributions (run_id, status, created_at ASC);

CREATE INDEX IF NOT EXISTS idx_historical_label_attributions_category
  ON model.historical_direction_label_attributions (primary_category)
  WHERE status = 'completed';

ALTER TABLE model.historical_direction_labels
  ADD COLUMN IF NOT EXISTS direction_correct BOOLEAN,
  ADD COLUMN IF NOT EXISTS regime_correct BOOLEAN;

UPDATE model.historical_direction_labels
SET direction_correct = predicted_direction = actual_direction,
    regime_correct = predicted_regime = actual_regime
WHERE actual_label IS NOT NULL
  AND direction_correct IS NULL;

INSERT INTO model.historical_direction_label_attributions (
  label_id, run_id, status, analysis_snapshot
)
SELECT label.label_id, label.run_id, 'pending', '{}'::jsonb
FROM model.historical_direction_labels AS label
JOIN model.historical_direction_label_runs AS run ON run.run_id = label.run_id
WHERE run.status = 'completed'
  AND label.status = 'completed'
  AND label.actual_label IS NOT NULL
  AND label.is_correct = false
ON CONFLICT (label_id) DO NOTHING;
