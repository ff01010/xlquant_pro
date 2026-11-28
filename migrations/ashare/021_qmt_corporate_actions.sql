CREATE TABLE IF NOT EXISTS market.stock_corporate_action (
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  ex_date DATE NOT NULL,
  interest NUMERIC,
  stock_bonus NUMERIC,
  stock_gift NUMERIC,
  allot_num NUMERIC,
  allot_price NUMERIC,
  gugai NUMERIC,
  dr NUMERIC(24, 12) NOT NULL CHECK (dr > 0),
  data_source TEXT NOT NULL DEFAULT 'qmt',
  synced_at TIMESTAMPTZ NOT NULL DEFAULT now(),
  PRIMARY KEY (stock_code, ex_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_corporate_action_date
  ON market.stock_corporate_action (ex_date, stock_code);
