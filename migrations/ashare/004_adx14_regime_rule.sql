ALTER TABLE model.historical_direction_label_runs
  ALTER COLUMN regime_rule_version SET DEFAULT 'adx14-v1';

UPDATE model.historical_direction_label_runs
SET regime_rule_version = 'adx14-v1'
WHERE regime_rule_version = 'minute-pivot-v1';
