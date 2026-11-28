ALTER TABLE model.research_model_version
  ADD COLUMN IF NOT EXISTS factor_definition_id UUID;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'model.research_model_version'::regclass
      AND conname = 'research_model_version_factor_definition_id_fkey'
  ) THEN
    ALTER TABLE model.research_model_version
      ADD CONSTRAINT research_model_version_factor_definition_id_fkey
      FOREIGN KEY (factor_definition_id)
      REFERENCES model.research_factor_definition (factor_definition_id);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_research_model_version_factor_definition
  ON model.research_model_version (factor_definition_id, created_at DESC);
