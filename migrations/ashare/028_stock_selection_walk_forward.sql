CREATE TABLE IF NOT EXISTS model.stock_selection_walk_forward_window (
  research_run_id UUID NOT NULL REFERENCES model.stock_selection_research_run (research_run_id),
  fold_key TEXT NOT NULL,
  segment TEXT NOT NULL CHECK (segment IN ('train', 'validation', 'test')),
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  metrics JSONB NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (research_run_id, fold_key, segment)
);
