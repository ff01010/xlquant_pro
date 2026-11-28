CREATE TABLE IF NOT EXISTS model.stock_selection_watch_observation (
  watch_id UUID NOT NULL,
  stock_code TEXT NOT NULL REFERENCES market.dim_stock (stock_code),
  trade_date DATE NOT NULL,
  state TEXT NOT NULL CHECK (state IN ('WAIT', 'BREAKOUT')),
  age_days SMALLINT NOT NULL CHECK (age_days >= 1),
  is_candidate BOOLEAN NOT NULL,
  signal_status TEXT,
  observation JSONB NOT NULL DEFAULT '{}'::jsonb,
  created_at TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (watch_id, trade_date)
);

CREATE INDEX IF NOT EXISTS idx_stock_selection_watch_observation_stock_date
  ON model.stock_selection_watch_observation (stock_code, trade_date DESC);

WITH expiry AS (
  SELECT watch.watch_id,
    (
      SELECT calendar.trade_date
      FROM market.dim_trade_calendar AS calendar
      WHERE calendar.is_open AND calendar.trade_date >= watch.state_date
      ORDER BY calendar.trade_date
      OFFSET 14 LIMIT 1
    ) AS expire_date
  FROM model.stock_selection_watch AS watch
)
UPDATE model.stock_selection_watch AS watch
SET expire_date = expiry.expire_date,
    updated_at = CURRENT_TIMESTAMP
FROM expiry
WHERE watch.watch_id = expiry.watch_id
  AND expiry.expire_date IS NOT NULL;
