ALTER TABLE model.research_prediction_record
  ADD COLUMN IF NOT EXISTS feature_cutoff TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS prediction_time TIMESTAMPTZ,
  ADD COLUMN IF NOT EXISTS execution_time TIMESTAMPTZ;
