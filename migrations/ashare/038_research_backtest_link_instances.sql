ALTER TABLE model.research_backtest_link
  ADD COLUMN IF NOT EXISTS backtest_instance_id TEXT;

UPDATE model.research_backtest_link
SET backtest_instance_id = 'legacy'
WHERE backtest_instance_id IS NULL;

ALTER TABLE model.research_backtest_link
  ALTER COLUMN backtest_instance_id SET NOT NULL;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM pg_constraint
    WHERE conrelid = 'model.research_backtest_link'::regclass
      AND conname = 'research_backtest_link_instance_id_check'
  ) THEN
    ALTER TABLE model.research_backtest_link
      ADD CONSTRAINT research_backtest_link_instance_id_check
      CHECK (backtest_instance_id ~ '^[a-z][a-z0-9_-]{0,31}$');
  END IF;
END $$;

ALTER TABLE model.research_backtest_link
  DROP CONSTRAINT IF EXISTS research_backtest_link_pkey;

ALTER TABLE model.research_backtest_link
  ADD CONSTRAINT research_backtest_link_pkey
  PRIMARY KEY (backtest_instance_id, backtest_run_id);

CREATE INDEX IF NOT EXISTS idx_research_backtest_link_dataset_updated
  ON model.research_backtest_link (signal_dataset_id, updated_at DESC);
