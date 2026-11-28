CREATE TABLE IF NOT EXISTS model.research_factor_definition (
  factor_definition_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  factor_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  formula TEXT NOT NULL,
  formula_hash CHAR(64) NOT NULL,
  required_window INTEGER NOT NULL CHECK (required_window > 0),
  status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
  validation_report JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, factor_key, version)
);

CREATE INDEX IF NOT EXISTS idx_research_factor_definition_visible
  ON model.research_factor_definition (team_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_factor_value_dataset (
  factor_value_dataset_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  dataset_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  factor_definition_id UUID NOT NULL REFERENCES model.research_factor_definition (factor_definition_id),
  instrument TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'generated', 'archived')),
  record_count INTEGER NOT NULL DEFAULT 0,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  generated_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  CHECK (start_date <= end_date),
  UNIQUE (owner_user_id, dataset_key, version)
);

CREATE INDEX IF NOT EXISTS idx_research_factor_value_dataset_definition
  ON model.research_factor_value_dataset (factor_definition_id, instrument, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_factor_value_record (
  factor_value_dataset_id UUID NOT NULL REFERENCES model.research_factor_value_dataset (factor_value_dataset_id) ON DELETE CASCADE,
  instrument TEXT NOT NULL,
  factor_time TIMESTAMPTZ NOT NULL,
  available_at TIMESTAMPTZ NOT NULL,
  factor_value DOUBLE PRECISION,
  quality_status TEXT NOT NULL,
  PRIMARY KEY (factor_value_dataset_id, instrument, factor_time),
  CHECK (available_at >= factor_time)
);

CREATE INDEX IF NOT EXISTS idx_research_factor_value_record_stream
  ON model.research_factor_value_record (factor_value_dataset_id, instrument, factor_time);
