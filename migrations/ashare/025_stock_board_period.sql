CREATE TABLE IF NOT EXISTS market.stock_board_period (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  effective_start DATE NOT NULL,
  effective_end DATE,
  board TEXT NOT NULL,
  data_source TEXT NOT NULL,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, effective_start),
  CHECK (effective_end IS NULL OR effective_end > effective_start)
);

CREATE INDEX IF NOT EXISTS idx_stock_board_period_date
  ON market.stock_board_period (effective_start, effective_end, stock_code);
