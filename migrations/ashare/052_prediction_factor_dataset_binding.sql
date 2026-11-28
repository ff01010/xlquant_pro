ALTER TABLE model.research_prediction_dataset
  ADD COLUMN IF NOT EXISTS factor_value_dataset_id UUID;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'model.research_prediction_dataset'::regclass
      AND conname = 'research_prediction_dataset_factor_value_dataset_id_fkey'
  ) THEN
    ALTER TABLE model.research_prediction_dataset
      ADD CONSTRAINT research_prediction_dataset_factor_value_dataset_id_fkey
      FOREIGN KEY (factor_value_dataset_id)
      REFERENCES model.research_factor_value_dataset (factor_value_dataset_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_research_prediction_dataset_factor_values
  ON model.research_prediction_dataset (factor_value_dataset_id, created_at DESC);
