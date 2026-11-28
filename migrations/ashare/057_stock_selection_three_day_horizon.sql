DO $$
DECLARE
  target_table REGCLASS;
  target_constraint TEXT;
BEGIN
  FOREACH target_table IN ARRAY ARRAY[
    'model.stock_selection_event_outcome'::regclass,
    'model.stock_selection_factor_result'::regclass,
    'model.stock_selection_factor_observation'::regclass,
    'model.stock_selection_signal_outcome'::regclass,
    'model.stock_selection_rank_ic_daily'::regclass,
    'model.stock_selection_rank_ic_summary'::regclass,
    'model.stock_selection_simulated_outcome'::regclass,
    'model.stock_selection_counterfactual_outcome'::regclass,
    'model.stock_selection_counterfactual_window_result'::regclass,
    'model.stock_selection_counterfactual_assessment'::regclass,
    'model.stock_selection_short_position_window_result'::regclass,
    'model.stock_selection_entry_parameter_outcome'::regclass,
    'model.stock_selection_entry_parameter_window_result'::regclass,
    'model.stock_selection_entry_parameter_assessment'::regclass
  ]
  LOOP
    FOR target_constraint IN
      SELECT conname
      FROM pg_constraint
      WHERE conrelid=target_table
        AND contype='c'
        AND pg_get_constraintdef(oid) LIKE '%horizon_days%'
    LOOP
      EXECUTE format(
        'ALTER TABLE %s DROP CONSTRAINT %I',
        target_table,
        target_constraint
      );
    END LOOP;
  END LOOP;
END $$;

ALTER TABLE model.stock_selection_event_outcome
  ADD CONSTRAINT stock_selection_event_outcome_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_factor_result
  ADD CONSTRAINT stock_selection_factor_result_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_factor_observation
  ADD CONSTRAINT stock_selection_factor_observation_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_signal_outcome
  ADD CONSTRAINT stock_selection_signal_outcome_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_rank_ic_daily
  ADD CONSTRAINT stock_selection_rank_ic_daily_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_rank_ic_summary
  ADD CONSTRAINT stock_selection_rank_ic_summary_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_simulated_outcome
  ADD CONSTRAINT stock_selection_simulated_outcome_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_counterfactual_outcome
  ADD CONSTRAINT stock_selection_counterfactual_outcome_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_counterfactual_window_result
  ADD CONSTRAINT stock_selection_cf_window_result_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_counterfactual_assessment
  ADD CONSTRAINT stock_selection_cf_assessment_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_short_position_window_result
  ADD CONSTRAINT stock_selection_short_position_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_entry_parameter_outcome
  ADD CONSTRAINT stock_selection_entry_outcome_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_entry_parameter_window_result
  ADD CONSTRAINT stock_selection_entry_window_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
ALTER TABLE model.stock_selection_entry_parameter_assessment
  ADD CONSTRAINT stock_selection_entry_assessment_horizon_check
  CHECK (horizon_days IN (3, 5, 10, 20, 40));
