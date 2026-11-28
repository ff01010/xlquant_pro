CREATE TABLE IF NOT EXISTS model.research_prediction_evaluation (
  prediction_dataset_id UUID NOT NULL,
  signal_id UUID NOT NULL,
  actual_label_id TEXT,
  status TEXT NOT NULL CHECK (status IN ('pending', 'settled', 'unresolved')),
  is_correct BOOLEAN,
  unresolved_reason TEXT,
  evaluated_at TIMESTAMPTZ,
  PRIMARY KEY (prediction_dataset_id, signal_id),
  FOREIGN KEY (prediction_dataset_id, signal_id)
    REFERENCES model.research_prediction_record (prediction_dataset_id, signal_id)
    ON DELETE CASCADE,
  CHECK (
    (status = 'settled' AND actual_label_id IS NOT NULL AND is_correct IS NOT NULL)
    OR (status = 'pending' AND actual_label_id IS NULL AND is_correct IS NULL)
    OR (status = 'unresolved' AND actual_label_id IS NULL AND is_correct IS NULL)
  )
);

CREATE INDEX IF NOT EXISTS idx_research_prediction_evaluation_status
  ON model.research_prediction_evaluation (prediction_dataset_id, status);
