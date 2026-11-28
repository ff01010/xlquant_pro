ALTER TABLE model.research_factor_definition
  ADD COLUMN IF NOT EXISTS source_type TEXT NOT NULL DEFAULT 'formula',
  ADD COLUMN IF NOT EXISTS source_code TEXT,
  ADD COLUMN IF NOT EXISTS source_hash CHAR(64),
  ADD COLUMN IF NOT EXISTS description TEXT NOT NULL DEFAULT '',
  ADD COLUMN IF NOT EXISTS tags JSONB NOT NULL DEFAULT '[]'::jsonb,
  ADD COLUMN IF NOT EXISTS entrypoint TEXT,
  ADD COLUMN IF NOT EXISTS input_contract JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS parameter_schema JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS output_contract JSONB NOT NULL DEFAULT '{}'::jsonb,
  ADD COLUMN IF NOT EXISTS runtime_id TEXT NOT NULL DEFAULT 'research-factor-v1',
  ADD COLUMN IF NOT EXISTS import_batch_id UUID;

UPDATE model.research_factor_definition
SET source_code = formula,
    source_hash = formula_hash,
    input_contract = jsonb_build_object(
      'timeframe', timeframe,
      'requiredWindow', required_window
    ),
    output_contract = '{"type":"number","frequency":"1d"}'::jsonb
WHERE source_code IS NULL;

ALTER TABLE model.research_factor_definition
  ALTER COLUMN source_code SET NOT NULL,
  ALTER COLUMN source_hash SET NOT NULL,
  ALTER COLUMN formula DROP NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'model.research_factor_definition'::regclass
      AND conname = 'research_factor_definition_source_type_check'
  ) THEN
    ALTER TABLE model.research_factor_definition
      ADD CONSTRAINT research_factor_definition_source_type_check
      CHECK (source_type IN ('formula', 'python'));
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS model.research_factor_import_batch (
  import_batch_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  filename TEXT NOT NULL,
  archive_hash CHAR(64) NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('processing', 'completed', 'partial_failed', 'failed')),
  item_count INTEGER NOT NULL DEFAULT 0 CHECK (item_count >= 0),
  imported_count INTEGER NOT NULL DEFAULT 0 CHECK (imported_count >= 0),
  duplicate_count INTEGER NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
  failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  completed_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, archive_hash)
);

CREATE INDEX IF NOT EXISTS idx_research_factor_import_batch_owner
  ON model.research_factor_import_batch (owner_user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_factor_import_item (
  import_item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  import_batch_id UUID NOT NULL REFERENCES model.research_factor_import_batch (import_batch_id) ON DELETE CASCADE,
  item_index INTEGER NOT NULL CHECK (item_index >= 0),
  factor_key TEXT,
  display_name TEXT,
  source_type TEXT CHECK (source_type IN ('formula', 'python')),
  source_path TEXT,
  source_hash CHAR(64),
  status TEXT NOT NULL CHECK (status IN ('imported', 'duplicate', 'conflict', 'failed')),
  factor_definition_id UUID REFERENCES model.research_factor_definition (factor_definition_id),
  error_code TEXT,
  error_message TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  UNIQUE (import_batch_id, item_index)
);

CREATE INDEX IF NOT EXISTS idx_research_factor_import_item_batch
  ON model.research_factor_import_item (import_batch_id, item_index);

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conrelid = 'model.research_factor_definition'::regclass
      AND conname = 'research_factor_definition_import_batch_id_fkey'
  ) THEN
    ALTER TABLE model.research_factor_definition
      ADD CONSTRAINT research_factor_definition_import_batch_id_fkey
      FOREIGN KEY (import_batch_id)
      REFERENCES model.research_factor_import_batch (import_batch_id);
  END IF;
END $$;
