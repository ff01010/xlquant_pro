CREATE TABLE IF NOT EXISTS market.stock_financial_report (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock(stock_code),
  report_date DATE NOT NULL,
  announcement_date DATE NOT NULL,
  revenue NUMERIC(24, 4),
  net_profit_parent NUMERIC(24, 4),
  operating_cash_flow NUMERIC(24, 4),
  total_assets NUMERIC(24, 4),
  total_liabilities NUMERIC(24, 4),
  total_equity NUMERIC(24, 4),
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (stock_code, report_date, data_source)
);

CREATE INDEX IF NOT EXISTS idx_stock_financial_report_available
  ON market.stock_financial_report(stock_code, announcement_date DESC, report_date DESC);

CREATE TABLE IF NOT EXISTS market.stock_financial_sync_status (
  stock_code TEXT PRIMARY KEY REFERENCES market.dim_stock(stock_code),
  requested_start DATE NOT NULL,
  requested_end DATE NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('completed', 'failed')),
  record_count INTEGER NOT NULL DEFAULT 0,
  attempt_count INTEGER NOT NULL DEFAULT 0,
  failure_reason TEXT,
  synced_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP
);

COMMENT ON TABLE market.stock_financial_report IS
  'QMT point-in-time A-share financial statements keyed by report period and disclosure date.';

COMMENT ON COLUMN market.stock_financial_report.announcement_date IS
  'Latest disclosure date among the statement values present in this row; use it as the PIT availability boundary.';
