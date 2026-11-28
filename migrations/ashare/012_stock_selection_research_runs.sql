CREATE TABLE IF NOT EXISTS model.stock_selection_research_run (
  research_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  study_key TEXT NOT NULL,
  study_version TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  observation_start DATE NOT NULL,
  observation_end DATE NOT NULL,
  methodology JSONB NOT NULL DEFAULT '{}'::jsonb,
  limitations JSONB NOT NULL DEFAULT '[]'::jsonb,
  started_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  failure_reason TEXT
);

CREATE TABLE IF NOT EXISTS model.stock_selection_factor_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  factor_key TEXT NOT NULL,
  bucket_label TEXT NOT NULL,
  horizon_days SMALLINT NOT NULL CHECK (horizon_days IN (5, 10, 20, 40)),
  sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
  average_excess_return NUMERIC(14, 8),
  median_excess_return NUMERIC(14, 8),
  excess_win_rate NUMERIC(14, 8),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (research_run_id, factor_key, bucket_label, horizon_days)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_factor_result_run
  ON model.stock_selection_factor_result (research_run_id, factor_key, horizon_days);
