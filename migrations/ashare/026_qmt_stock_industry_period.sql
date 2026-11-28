CREATE TABLE IF NOT EXISTS market.stock_industry_period (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  industry_standard TEXT NOT NULL,
  industry_code TEXT NOT NULL,
  industry_name TEXT NOT NULL,
  effective_start DATE NOT NULL,
  effective_end DATE,
  data_source TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, industry_standard, effective_start),
  CHECK (effective_end IS NULL OR effective_end > effective_start)
);

CREATE INDEX IF NOT EXISTS idx_stock_industry_period_date
  ON market.stock_industry_period (industry_standard, effective_start, effective_end, stock_code);
