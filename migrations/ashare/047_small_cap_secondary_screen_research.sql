ALTER TABLE model.small_cap_variant_result
  ADD COLUMN IF NOT EXISTS variant_parameters JSONB NOT NULL DEFAULT '{}'::jsonb;

CREATE INDEX IF NOT EXISTS idx_small_cap_variant_result_parameters
  ON model.small_cap_variant_result USING GIN (variant_parameters);
