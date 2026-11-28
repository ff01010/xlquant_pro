ALTER TABLE model.small_cap_rebalance_selection
  DROP CONSTRAINT IF EXISTS small_cap_rebalance_selection_execution_status_check;

ALTER TABLE model.small_cap_rebalance_selection
  ADD CONSTRAINT small_cap_rebalance_selection_execution_status_check
  CHECK (
    execution_status IN (
      'pending',
      'bought',
      'held',
      'blocked_limit_up',
      'blocked_st',
      'missing_bar',
      'risk_off_cash'
    )
  );
