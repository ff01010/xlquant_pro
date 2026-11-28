CREATE TABLE IF NOT EXISTS model.small_cap_research_run (
  research_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  strategy_version TEXT NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  methodology JSONB NOT NULL DEFAULT '{}'::jsonb,
  failure_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TIMESTAMPTZ,
  CHECK (end_date >= start_date)
);

CREATE TABLE IF NOT EXISTS model.small_cap_variant_result (
  research_run_id UUID NOT NULL REFERENCES model.small_cap_research_run (research_run_id),
  variant_key TEXT NOT NULL,
  size_metric TEXT NOT NULL CHECK (size_metric IN ('total_market_cap', 'circulating_market_cap')),
  rebalance_frequency TEXT NOT NULL CHECK (rebalance_frequency IN ('weekly', 'monthly')),
  holding_count SMALLINT NOT NULL CHECK (holding_count > 0),
  minimum_listing_days SMALLINT NOT NULL CHECK (minimum_listing_days >= 0),
  minimum_average_amount_20 NUMERIC(20, 2) NOT NULL CHECK (minimum_average_amount_20 >= 0),
  cumulative_return NUMERIC(18, 8),
  annualized_return NUMERIC(18, 8),
  benchmark_return NUMERIC(18, 8),
  excess_return NUMERIC(18, 8),
  maximum_drawdown NUMERIC(18, 8),
  annualized_volatility NUMERIC(18, 8),
  sharpe_ratio NUMERIC(18, 8),
  annual_turnover NUMERIC(18, 8),
  total_trading_cost NUMERIC(20, 4),
  total_delisting_write_off NUMERIC(20, 4) NOT NULL DEFAULT 0,
  rebalance_count INTEGER NOT NULL DEFAULT 0,
  average_holding_count NUMERIC(10, 4),
  positive_window_count SMALLINT NOT NULL DEFAULT 0,
  test_window_count SMALLINT NOT NULL DEFAULT 0,
  median_window_excess_return NUMERIC(18, 8),
  worst_window_excess_return NUMERIC(18, 8),
  assessment_status TEXT NOT NULL CHECK (
    assessment_status IN ('待评估', '建议人工复核', '证据不足', '未通过')
  ),
  assessment_reason TEXT NOT NULL,
  PRIMARY KEY (research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.small_cap_variant_window_result (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  window_key TEXT NOT NULL,
  window_start DATE NOT NULL,
  window_end DATE NOT NULL,
  cumulative_return NUMERIC(18, 8),
  benchmark_return NUMERIC(18, 8),
  excess_return NUMERIC(18, 8),
  maximum_drawdown NUMERIC(18, 8),
  annualized_volatility NUMERIC(18, 8),
  sharpe_ratio NUMERIC(18, 8),
  turnover NUMERIC(18, 8),
  trading_cost NUMERIC(20, 4),
  PRIMARY KEY (research_run_id, variant_key, window_key),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.small_cap_variant_result (research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.small_cap_nav_daily (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  trade_date DATE NOT NULL,
  net_asset_value NUMERIC(20, 6) NOT NULL,
  normalized_nav NUMERIC(18, 8) NOT NULL,
  benchmark_nav NUMERIC(18, 8),
  daily_return NUMERIC(18, 8),
  drawdown NUMERIC(18, 8),
  holding_count SMALLINT NOT NULL,
  turnover NUMERIC(18, 8) NOT NULL DEFAULT 0,
  trading_cost NUMERIC(20, 4) NOT NULL DEFAULT 0,
  delisting_write_off NUMERIC(20, 4) NOT NULL DEFAULT 0,
  PRIMARY KEY (research_run_id, variant_key, trade_date),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.small_cap_variant_result (research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.small_cap_rebalance_selection (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  signal_date DATE NOT NULL,
  entry_date DATE NOT NULL,
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  size_rank SMALLINT NOT NULL,
  market_cap NUMERIC(24, 4) NOT NULL,
  average_amount_20 NUMERIC(20, 2) NOT NULL,
  target_weight NUMERIC(14, 8) NOT NULL,
  execution_status TEXT NOT NULL CHECK (
    execution_status IN ('pending', 'bought', 'held', 'blocked_limit_up', 'blocked_st', 'missing_bar')
  ),
  PRIMARY KEY (research_run_id, variant_key, signal_date, stock_code),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.small_cap_variant_result (research_run_id, variant_key)
);

CREATE INDEX IF NOT EXISTS idx_small_cap_variant_result_rank
  ON model.small_cap_variant_result (
    research_run_id, assessment_status, positive_window_count DESC, annualized_return DESC
  );

CREATE INDEX IF NOT EXISTS idx_small_cap_rebalance_selection_date
  ON model.small_cap_rebalance_selection (research_run_id, signal_date, variant_key);

ALTER TABLE model.small_cap_variant_result
  ADD COLUMN IF NOT EXISTS total_delisting_write_off NUMERIC(20, 4) NOT NULL DEFAULT 0;

ALTER TABLE model.small_cap_nav_daily
  ADD COLUMN IF NOT EXISTS delisting_write_off NUMERIC(20, 4) NOT NULL DEFAULT 0;
