ALTER TABLE model.stock_selection_watch_history
  DROP CONSTRAINT IF EXISTS stock_selection_watch_history_end_reason_check;

ALTER TABLE model.stock_selection_watch_history
  ADD CONSTRAINT stock_selection_watch_history_end_reason_check
  CHECK (end_reason IN ('ENTRY', 'FAILED', 'EXPIRED', 'SUPERSEDED'));
