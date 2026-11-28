UPDATE model.stock_selection_simulated_entry AS entry
SET status='triggered',
  unavailable_reason=NULL,
  entry_date=NULL,
  entry_price=NULL,
  entered_at=NULL,
  exit_policy_version=NULL,
  exit_policy_applied_at=NULL
FROM model.stock_selection_run AS run
WHERE run.run_id=entry.source_run_id
  AND run.strategy_key='trend_strength'
  AND run.strategy_version='v1.13'
  AND entry.entry_rule='breakout_same_close'
  AND entry.entry_price_basis='same_close'
  AND entry.status='skipped'
  AND entry.unavailable_reason='涨停不可成交'
  AND entry.strategy_valid;
