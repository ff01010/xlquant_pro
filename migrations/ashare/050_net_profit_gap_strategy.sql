CREATE TABLE IF NOT EXISTS market.stock_earnings_event (
  event_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  stock_code TEXT NOT NULL REFERENCES market.dim_stock(stock_code),
  report_date DATE NOT NULL,
  announcement_date DATE NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('forecast', 'express', 'report')),
  net_profit NUMERIC(24, 4),
  net_profit_previous NUMERIC(24, 4),
  net_profit_growth_yoy NUMERIC(18, 8),
  forecast_type TEXT,
  event_summary TEXT,
  source_industry TEXT,
  data_source TEXT NOT NULL CHECK (data_source IN ('qmt', 'akshare')),
  source_payload JSONB NOT NULL DEFAULT '{}'::jsonb,
  fetched_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  UNIQUE (stock_code, report_date, announcement_date, event_type, data_source)
);

CREATE INDEX IF NOT EXISTS idx_stock_earnings_event_announcement
  ON market.stock_earnings_event (announcement_date, event_type, stock_code);

CREATE INDEX IF NOT EXISTS idx_stock_earnings_event_growth
  ON market.stock_earnings_event (event_type, net_profit_growth_yoy DESC)
  WHERE net_profit_growth_yoy IS NOT NULL;

CREATE TABLE IF NOT EXISTS market.stock_earnings_event_sync_status (
  report_date DATE NOT NULL,
  event_type TEXT NOT NULL CHECK (event_type IN ('forecast', 'express', 'report')),
  data_source TEXT NOT NULL CHECK (data_source IN ('qmt', 'akshare')),
  status TEXT NOT NULL CHECK (status IN ('completed', 'failed')),
  record_count INTEGER NOT NULL DEFAULT 0,
  failure_reason TEXT,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (report_date, event_type, data_source)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_research_run (
  research_run_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  strategy_version TEXT NOT NULL,
  start_date DATE NOT NULL,
  end_date DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
  methodology JSONB NOT NULL DEFAULT '{}'::jsonb,
  recommended_variant TEXT,
  failure_reason TEXT,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  completed_at TIMESTAMPTZ,
  CHECK (end_date >= start_date)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_variant_result (
  research_run_id UUID NOT NULL REFERENCES model.net_profit_gap_research_run(research_run_id),
  variant_key TEXT NOT NULL,
  variant_parameters JSONB NOT NULL,
  signal_count INTEGER NOT NULL DEFAULT 0,
  trade_count INTEGER NOT NULL DEFAULT 0,
  win_rate NUMERIC(18, 8),
  average_trade_return NUMERIC(18, 8),
  median_trade_return NUMERIC(18, 8),
  cumulative_return NUMERIC(18, 8),
  annualized_return NUMERIC(18, 8),
  benchmark_return NUMERIC(18, 8),
  excess_return NUMERIC(18, 8),
  maximum_drawdown NUMERIC(18, 8),
  annualized_volatility NUMERIC(18, 8),
  sharpe_ratio NUMERIC(18, 8),
  annual_turnover NUMERIC(18, 8),
  average_holding_days NUMERIC(18, 4),
  total_trading_cost NUMERIC(20, 4) NOT NULL DEFAULT 0,
  positive_window_count SMALLINT NOT NULL DEFAULT 0,
  test_window_count SMALLINT NOT NULL DEFAULT 0,
  event_outcomes JSONB NOT NULL DEFAULT '{}'::jsonb,
  assessment_status TEXT NOT NULL CHECK (
    assessment_status IN ('待评估', '建议人工复核', '证据不足', '未通过')
  ),
  assessment_reason TEXT NOT NULL,
  PRIMARY KEY (research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_variant_window_result (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  window_key TEXT NOT NULL,
  window_start DATE NOT NULL,
  window_end DATE NOT NULL,
  signal_count INTEGER NOT NULL DEFAULT 0,
  trade_count INTEGER NOT NULL DEFAULT 0,
  win_rate NUMERIC(18, 8),
  cumulative_return NUMERIC(18, 8),
  benchmark_return NUMERIC(18, 8),
  excess_return NUMERIC(18, 8),
  maximum_drawdown NUMERIC(18, 8),
  sharpe_ratio NUMERIC(18, 8),
  PRIMARY KEY (research_run_id, variant_key, window_key),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.net_profit_gap_variant_result(research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_signal (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  event_id UUID NOT NULL REFERENCES market.stock_earnings_event(event_id),
  stock_code TEXT NOT NULL REFERENCES market.dim_stock(stock_code),
  announcement_date DATE NOT NULL,
  reaction_date DATE NOT NULL,
  planned_entry_date DATE,
  event_type TEXT NOT NULL,
  net_profit_growth_yoy NUMERIC(18, 8) NOT NULL,
  opening_gap NUMERIC(18, 8) NOT NULL,
  bullish_close BOOLEAN NOT NULL,
  rank SMALLINT,
  execution_status TEXT NOT NULL CHECK (
    execution_status IN (
      'candidate', 'bought', 'capacity_full', 'blocked_limit_up',
      'blocked_st', 'suspended', 'missing_bar'
    )
  ),
  PRIMARY KEY (research_run_id, variant_key, event_id),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.net_profit_gap_variant_result(research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_trade (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  event_id UUID NOT NULL REFERENCES market.stock_earnings_event(event_id),
  stock_code TEXT NOT NULL REFERENCES market.dim_stock(stock_code),
  entry_date DATE NOT NULL,
  entry_price NUMERIC(20, 6) NOT NULL,
  exit_date DATE NOT NULL,
  exit_price NUMERIC(20, 6) NOT NULL,
  holding_days INTEGER NOT NULL,
  gross_return NUMERIC(18, 8) NOT NULL,
  net_return NUMERIC(18, 8) NOT NULL,
  exit_reason TEXT NOT NULL CHECK (
    exit_reason IN ('take_profit', 'stop_loss', 'max_holding', 'delisted', 'backtest_end')
  ),
  trading_cost NUMERIC(20, 4) NOT NULL DEFAULT 0,
  PRIMARY KEY (research_run_id, variant_key, event_id),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.net_profit_gap_variant_result(research_run_id, variant_key)
);

CREATE TABLE IF NOT EXISTS model.net_profit_gap_nav_daily (
  research_run_id UUID NOT NULL,
  variant_key TEXT NOT NULL,
  trade_date DATE NOT NULL,
  normalized_nav NUMERIC(18, 8) NOT NULL,
  benchmark_nav NUMERIC(18, 8),
  daily_return NUMERIC(18, 8),
  drawdown NUMERIC(18, 8),
  holding_count SMALLINT NOT NULL,
  cash_ratio NUMERIC(18, 8) NOT NULL,
  PRIMARY KEY (research_run_id, variant_key, trade_date),
  FOREIGN KEY (research_run_id, variant_key)
    REFERENCES model.net_profit_gap_variant_result(research_run_id, variant_key)
);

CREATE INDEX IF NOT EXISTS idx_net_profit_gap_signal_date
  ON model.net_profit_gap_signal (research_run_id, reaction_date DESC, variant_key);

CREATE INDEX IF NOT EXISTS idx_net_profit_gap_trade_exit
  ON model.net_profit_gap_trade (research_run_id, exit_date DESC, variant_key);

COMMENT ON TABLE market.stock_earnings_event IS
  'Point-in-time earnings forecast, express report, and formal report events used by the net-profit-gap strategy.';

COMMENT ON COLUMN market.stock_earnings_event.announcement_date IS
  'Date-only public availability boundary. Trading reactions must use a trade date strictly after this date.';
