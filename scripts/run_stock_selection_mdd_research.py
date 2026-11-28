"""Persist batched max-drawdown event observations for factor research."""

from __future__ import annotations

import argparse
from datetime import date
from uuid import UUID

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view
from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


def _window_mdd(closes: np.ndarray) -> np.ndarray:
  windows = sliding_window_view(closes, 60)
  peaks = np.maximum.accumulate(windows, axis=1)
  return np.max(1 - windows / peaks, axis=1)


def _bucket(value: float) -> str:
  if value < 0.10:
    return "低于10%"
  if value < 0.15:
    return "10%至15%"
  if value < 0.20:
    return "15%至20%"
  if value < 0.25:
    return "20%至25%"
  return "不低于25%"


def _load_prices(connection: Connection, batch_id: int, batch_count: int) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT p.stock_code,p.trade_date,p.open,p.high,p.low,p.close,(st.stock_code IS NOT NULL) AS is_st
      FROM market.raw_daily_price p JOIN market.dim_stock s ON s.stock_code=p.stock_code
      JOIN market.stock_lifecycle_period lifecycle ON lifecycle.stock_code=p.stock_code
        AND lifecycle.listing_date<=p.trade_date
        AND (lifecycle.delist_date IS NULL OR lifecycle.delist_date>p.trade_date)
        AND (lifecycle.suspension_date IS NULL OR lifecycle.suspension_date>p.trade_date)
      LEFT JOIN market.stock_st_daily st ON st.stock_code=p.stock_code AND st.trade_date=p.trade_date AND st.data_source='qmt'
      WHERE NOT COALESCE(p.is_suspended,false) AND p.open>0 AND p.high>0 AND p.low>0 AND p.close>0
        AND p.stock_code NOT LIKE '200%%.SZ' AND p.stock_code NOT LIKE '900%%.SH'
        AND mod(abs(hashtext(p.stock_code)), %(batch_count)s)=%(batch_id)s
      ORDER BY p.stock_code,p.trade_date""",
    connection,
    params={"batch_count": batch_count, "batch_id": batch_id},
  )


def _load_calendar(connection: Connection) -> pd.DataFrame:
  frame = pd.read_sql_query(
    """SELECT trade_date,open,close FROM market.raw_daily_index
      WHERE index_code='000300.SH' AND open>0 AND close>0 ORDER BY trade_date""",
    connection,
  )
  frame["entry_date"] = frame["trade_date"].shift(-1)
  frame["exit_date"] = frame["trade_date"].shift(-20)
  frame["benchmark_return"] = frame["close"].shift(-20) / frame["open"].shift(-1) - 1
  return frame.set_index("trade_date")


def _stock_observations(frame: pd.DataFrame, calendar: pd.DataFrame) -> pd.DataFrame:
  frame = frame.reset_index(drop=True).copy()
  if len(frame) < 80:
    return pd.DataFrame()
  frame["mdd"] = np.nan
  frame.loc[59:, "mdd"] = _window_mdd(frame["close"].to_numpy(dtype=float))
  frame = frame.merge(
    calendar[["entry_date", "exit_date", "benchmark_return"]],
    left_on="trade_date",
    right_index=True,
    how="left",
  )
  lookup = frame.set_index("trade_date")
  frame["entry_open"] = lookup["open"].reindex(frame["entry_date"]).to_numpy()
  frame["exit_close"] = lookup["close"].reindex(frame["exit_date"]).to_numpy()
  frame["excess_return"] = frame["exit_close"] / frame["entry_open"] - 1 - frame["benchmark_return"]
  _add_excursions(frame)
  return frame.loc[
    (frame["trade_date"] >= date(2021, 1, 12)) & ~frame["is_st"],
    ["stock_code", "trade_date", "mdd", "excess_return", "mfe", "mae"],
  ].dropna()


def _add_excursions(frame: pd.DataFrame) -> None:
  position = pd.Series(np.arange(len(frame)), index=frame["trade_date"])
  starts = frame["entry_date"].map(position)
  ends = frame["exit_date"].map(position)
  entries = frame["entry_open"].to_numpy(dtype=float)
  valid = starts.notna() & ends.notna() & (ends - starts == 19) & (entries > 0)
  start_indexes = starts.loc[valid].astype(int).to_numpy()
  mfe = np.full(len(frame), np.nan)
  mae = np.full(len(frame), np.nan)
  high_windows = sliding_window_view(frame["high"].to_numpy(dtype=float), 20)
  low_windows = sliding_window_view(frame["low"].to_numpy(dtype=float), 20)
  mfe[valid.to_numpy()] = high_windows[start_indexes].max(axis=1) / entries[valid.to_numpy()] - 1
  mae[valid.to_numpy()] = low_windows[start_indexes].min(axis=1) / entries[valid.to_numpy()] - 1
  frame["mfe"] = mfe
  frame["mae"] = mae


def _persist(connection: Connection, run_id: UUID, observations: pd.DataFrame) -> int:
  with connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE factor_observation_stage (LIKE model.stock_selection_factor_observation INCLUDING DEFAULTS) ON COMMIT DROP")
    with cursor.copy("COPY factor_observation_stage (research_run_id,stock_code,signal_date,factor_key,bucket_label,horizon_days,excess_return,mfe,mae) FROM STDIN") as copy:
      for row in observations.itertuples(index=False):
        copy.write_row((run_id, row.stock_code, row.trade_date, "max_drawdown60", _bucket(row.mdd), 20, row.excess_return, row.mfe, row.mae))
    cursor.execute("""INSERT INTO model.stock_selection_factor_observation
      SELECT * FROM factor_observation_stage ON CONFLICT DO NOTHING""")
    inserted = cursor.rowcount
  connection.commit()
  return inserted


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--batch-id", type=int, required=True)
  parser.add_argument("--batch-count", type=int, default=20)
  args = parser.parse_args()
  connection = Connection.connect(host=ASHARE_DB_HOST, port=ASHARE_DB_PORT, dbname=ASHARE_DB_NAME, user=ASHARE_DB_USER, password=ASHARE_DB_PASSWORD)
  prices = _load_prices(connection, args.batch_id, args.batch_count)
  calendar = _load_calendar(connection)
  observations = pd.concat((_stock_observations(frame, calendar) for _, frame in prices.groupby("stock_code", sort=False)), ignore_index=True).dropna()
  inserted = _persist(connection, args.run_id, observations)
  connection.close()
  print(f"batch={args.batch_id}/{args.batch_count - 1} observations={len(observations)} inserted={inserted}")


if __name__ == "__main__":
  main()
