CREATE TABLE IF NOT EXISTS model.stock_selection_v12_candidate_result (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  fold_key TEXT NOT NULL,
  segment TEXT NOT NULL CHECK (segment IN ('train', 'validation', 'test')),
  candidate_key TEXT NOT NULL,
  candidate_config JSONB NOT NULL,
  selected_for_test BOOLEAN NOT NULL DEFAULT false,
  selection_reason TEXT,
  sample_count INTEGER NOT NULL CHECK (sample_count >= 0),
  breakout_count INTEGER NOT NULL CHECK (breakout_count >= 0),
  breakout_rate NUMERIC(14, 8),
  average_r3 NUMERIC(14, 8),
  average_r5 NUMERIC(14, 8),
  average_r10 NUMERIC(14, 8),
  average_mfe10 NUMERIC(14, 8),
  average_mae10 NUMERIC(14, 8),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (research_run_id, fold_key, segment, candidate_key)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_v12_candidate_result_lookup
  ON model.stock_selection_v12_candidate_result (research_run_id, fold_key, segment, selected_for_test);
