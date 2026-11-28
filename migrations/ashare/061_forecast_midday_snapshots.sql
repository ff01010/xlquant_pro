CREATE TABLE IF NOT EXISTS market.forecast_midday_snapshots (
  symbol TEXT NOT NULL,
  cutoff_at TIMESTAMPTZ NOT NULL,
  data_source TEXT NOT NULL,
  morning_bar JSONB NOT NULL,
  PRIMARY KEY (cutoff_at, symbol)
);
