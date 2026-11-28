CREATE TABLE IF NOT EXISTS model.research_label_schema (
  label_schema_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  schema_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  labels JSONB NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, schema_key, version)
);

CREATE INDEX IF NOT EXISTS idx_research_label_schema_visible
  ON model.research_label_schema (team_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_action_policy (
  action_policy_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  policy_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  label_schema_id UUID NOT NULL REFERENCES model.research_label_schema (label_schema_id),
  mappings JSONB NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, policy_key, version)
);

CREATE INDEX IF NOT EXISTS idx_research_action_policy_schema
  ON model.research_action_policy (label_schema_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_model_version (
  model_version_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  model_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  label_schema_id UUID NOT NULL REFERENCES model.research_label_schema (label_schema_id),
  source_code TEXT NOT NULL,
  source_hash CHAR(64) NOT NULL,
  input_contract JSONB NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'validated', 'published', 'archived')),
  validation_report JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, model_key, version)
);

CREATE INDEX IF NOT EXISTS idx_research_model_version_schema
  ON model.research_model_version (label_schema_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS model.research_prediction_dataset (
  prediction_dataset_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  dataset_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  model_version_id UUID NOT NULL REFERENCES model.research_model_version (model_version_id),
  label_schema_id UUID NOT NULL REFERENCES model.research_label_schema (label_schema_id),
  timeframe TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('draft', 'generated', 'evaluated', 'archived')),
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, dataset_key, version)
);

CREATE TABLE IF NOT EXISTS model.research_prediction_record (
  prediction_dataset_id UUID NOT NULL REFERENCES model.research_prediction_dataset (prediction_dataset_id) ON DELETE CASCADE,
  signal_id UUID NOT NULL,
  instrument TEXT NOT NULL,
  signal_time TIMESTAMPTZ NOT NULL,
  available_at TIMESTAMPTZ NOT NULL,
  effective_at TIMESTAMPTZ NOT NULL,
  sequence INTEGER NOT NULL CHECK (sequence > 0),
  predicted_label_id TEXT,
  feature_input_hash CHAR(64),
  quality_status TEXT NOT NULL,
  diagnostic JSONB NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (prediction_dataset_id, signal_id),
  UNIQUE (prediction_dataset_id, instrument, effective_at, sequence),
  CHECK (available_at <= effective_at)
);

CREATE INDEX IF NOT EXISTS idx_research_prediction_record_stream
  ON model.research_prediction_record (prediction_dataset_id, instrument, effective_at, sequence, signal_id);

CREATE TABLE IF NOT EXISTS model.research_signal_dataset (
  signal_dataset_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  owner_user_id VARCHAR(255) NOT NULL,
  team_id TEXT NOT NULL DEFAULT 'default',
  visibility TEXT NOT NULL CHECK (visibility IN ('private', 'team')),
  dataset_key TEXT NOT NULL,
  version INTEGER NOT NULL CHECK (version > 0),
  display_name TEXT NOT NULL,
  prediction_dataset_id UUID NOT NULL REFERENCES model.research_prediction_dataset (prediction_dataset_id),
  action_policy_id UUID NOT NULL REFERENCES model.research_action_policy (action_policy_id),
  status TEXT NOT NULL CHECK (status IN ('draft', 'published', 'archived')),
  manifest JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  published_at TIMESTAMPTZ,
  archived_at TIMESTAMPTZ,
  UNIQUE (owner_user_id, dataset_key, version)
);

CREATE TABLE IF NOT EXISTS model.research_signal_record (
  signal_dataset_id UUID NOT NULL REFERENCES model.research_signal_dataset (signal_dataset_id) ON DELETE CASCADE,
  signal_id UUID NOT NULL,
  instrument TEXT NOT NULL,
  timeframe TEXT NOT NULL,
  signal_time TIMESTAMPTZ NOT NULL,
  available_at TIMESTAMPTZ NOT NULL,
  effective_at TIMESTAMPTZ NOT NULL,
  sequence INTEGER NOT NULL CHECK (sequence > 0),
  predicted_label_id TEXT NOT NULL,
  action TEXT NOT NULL CHECK (action IN ('long', 'short', 'flat')),
  model_version_id UUID NOT NULL REFERENCES model.research_model_version (model_version_id),
  source_hash CHAR(64) NOT NULL,
  diagnostic JSONB NOT NULL DEFAULT '{}'::jsonb,
  PRIMARY KEY (signal_dataset_id, signal_id),
  UNIQUE (signal_dataset_id, instrument, effective_at, sequence),
  CHECK (available_at <= effective_at)
);

CREATE INDEX IF NOT EXISTS idx_research_signal_record_stream
  ON model.research_signal_record (signal_dataset_id, instrument, effective_at, sequence, signal_id);
