ALTER TABLE model.stock_selection_event_outcome
  DROP CONSTRAINT IF EXISTS stock_selection_event_outcome_status_check;

ALTER TABLE model.stock_selection_event_outcome
  ADD CONSTRAINT stock_selection_event_outcome_status_check
  CHECK (status IN ('pending', 'completed', 'skipped', 'suppressed'));

ALTER TABLE model.stock_selection_event_outcome
  DROP CONSTRAINT IF EXISTS stock_selection_event_outcome_check;

ALTER TABLE model.stock_selection_event_outcome
  ADD CONSTRAINT stock_selection_event_outcome_check
  CHECK (
    (status = 'completed' AND entry_date IS NOT NULL AND exit_date IS NOT NULL
      AND entry_price IS NOT NULL AND exit_price IS NOT NULL
      AND stock_return IS NOT NULL AND benchmark_return IS NOT NULL
      AND excess_return IS NOT NULL AND mfe IS NOT NULL AND mae IS NOT NULL)
    OR status IN ('pending', 'skipped', 'suppressed')
  );

CREATE INDEX IF NOT EXISTS idx_stock_selection_event_outcome_lifecycle
  ON model.stock_selection_event_outcome
  (stock_code, horizon_days, signal_date, status);
