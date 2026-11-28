"""Build reproducible historical trend-signal observations in bounded batches."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any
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

_HORIZONS = (3, 5, 10, 20)
_OBSERVATION_START = date(2021, 8, 2)
_UNIVERSE = "沪深北 A 股；按证券实体、板别、停牌和 QMT 时点复权因子过滤；ST 需人工排除的阶段 B 研究"


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _prepare_rs(connection: Connection, run_id: UUID) -> int:
  with connection.cursor() as cursor:
    cursor.execute(
      "DELETE FROM model.stock_selection_rs_observation WHERE research_run_id=%s",
      (run_id,),
    )
    cursor.execute(_RS_INSERT_SQL, (_OBSERVATION_START, run_id))
    inserted = cursor.rowcount
  connection.commit()
  return inserted


def _aggregate(connection: Connection, run_id: UUID) -> int:
  with connection.cursor() as cursor:
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id))
    result_count = cursor.rowcount
    cursor.execute(
      """UPDATE model.stock_selection_research_run
        SET status='completed',completed_at=now(),failure_reason=NULL,
          methodology=methodology || %s::jsonb
        WHERE research_run_id=%s""",
      (json.dumps({
        "data_stage": "B_point_in_time",
        "universe_coverage": "exchange_delist_covered_instrument_period_a_share_only",
        "signal_events": "formal_v1_1_hard_filters",
        "accessibility": "entry_limit_up_and_suspension_explicit",
        "price_basis": "raw_price_times_qmt_cumulative_dr",
        "industry_gap_policy": "accepted_gap_industry_score_zero",
        "st_filter_mode": "manual_required",
        "result_factor_key": "signal_status",
      }, ensure_ascii=False), run_id),
    )
  connection.commit()
  return result_count


def _load_prices(connection: Connection, batch_id: int, batch_count: int) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT p.stock_code,p.trade_date,p.open,p.high,p.low,p.close,p.pre_close,
        p.volume,p.amount,COALESCE(p.is_suspended,false) AS is_suspended,
        false AS is_st,board.board,factor.cumulative_dr AS adjustment_factor
      FROM market.raw_daily_price p
      JOIN market.stock_instrument_period instrument ON instrument.stock_code=p.stock_code
        AND instrument.listing_date<=p.trade_date
        AND (instrument.delist_date IS NULL OR instrument.delist_date>p.trade_date)
        AND (instrument.suspension_date IS NULL OR instrument.suspension_date>p.trade_date)
      JOIN market.stock_board_period board ON board.stock_code=p.stock_code
        AND board.effective_start<=p.trade_date
        AND (board.effective_end IS NULL OR board.effective_end>p.trade_date)
      JOIN market.stock_adjustment_factor_daily factor ON factor.stock_code=p.stock_code
        AND factor.trade_date=p.trade_date AND factor.data_source='qmt'
      WHERE p.stock_code NOT LIKE '200%%.SZ' AND p.stock_code NOT LIKE '900%%.SH'
        AND mod(abs(hashtext(p.stock_code)), %(batch_count)s)=%(batch_id)s
      ORDER BY p.stock_code,p.trade_date""",
    connection,
    params={"batch_count": batch_count, "batch_id": batch_id},
  )


def _load_rs(connection: Connection, run_id: UUID, codes: list[str]) -> pd.DataFrame:
  if not codes:
    return pd.DataFrame(columns=["stock_code", "trade_date", "rs_percentile"])
  return pd.read_sql_query(
    """SELECT stock_code,trade_date,rs_percentile
      FROM model.stock_selection_rs_observation
      WHERE research_run_id=%(run_id)s AND stock_code=ANY(%(codes)s)""",
    connection,
    params={"run_id": run_id, "codes": codes},
  )


def _load_index(connection: Connection) -> pd.DataFrame:
  frame = pd.read_sql_query(
    """SELECT trade_date,open,close FROM market.raw_daily_index
      WHERE index_code='000300.SH' AND open>0 AND close>0 ORDER BY trade_date""",
    connection,
  )
  return frame.set_index("trade_date")


def _rolling_mdd(values: np.ndarray, window: int = 60) -> np.ndarray:
  result = np.full(len(values), np.nan)
  if len(values) < window:
    return result
  windows = sliding_window_view(values, window)
  peaks = np.maximum.accumulate(windows, axis=1)
  result[window - 1:] = np.max(1 - windows / peaks, axis=1)
  return result


def _add_features(frame: pd.DataFrame) -> pd.DataFrame:
  data = frame.loc[
    ~frame["is_suspended"]
    & frame[["open", "high", "low", "close"]].gt(0).all(axis=1)
    & frame["volume"].notna()
    & frame["amount"].notna()
  ].copy()
  data["history_days"] = np.arange(1, len(data) + 1)
  raw_close = data["close"].copy()
  raw_pre_close = data["pre_close"].copy()
  threshold = np.where(
    data["board"].eq("北交所"),
    0.30,
    np.where(data["board"].isin(["创业板", "科创板"]), 0.20, 0.10),
  )
  data["limit_up"] = (raw_close / raw_pre_close - 1).round(4) >= threshold
  for field in ("open", "high", "low", "close"):
    data[field] = data[field] * data["adjustment_factor"]
  close = data["close"]
  high = data["high"]
  volume = data["volume"]
  for window in (20, 60, 120):
    data[f"ma{window}"] = close.rolling(window).mean()
  data["slope20_5"] = data["ma20"] / data["ma20"].shift(5) - 1
  data["slope60_20"] = data["ma60"] / data["ma60"].shift(20) - 1
  data["slope120_20"] = data["ma120"] / data["ma120"].shift(20) - 1
  data["near60"] = close / high.rolling(60).max()
  data["near120"] = close / high.rolling(120).max()
  data["return5"] = close / close.shift(5) - 1
  data["three_day_limit_up"] = data["limit_up"].rolling(3).sum().eq(3)
  data["amount20"] = data["amount"].rolling(20).mean()
  previous = close.shift(1)
  true_range = pd.concat((high - data["low"], (high - previous).abs(), (data["low"] - previous).abs()), axis=1).max(axis=1)
  data["atr_ratio"] = true_range.rolling(14).mean() / close
  data["max_drawdown60"] = _rolling_mdd(close.to_numpy(dtype=float))
  data["high60_prev"] = high.rolling(60).max().shift(1)
  data["avg_volume20_prev"] = volume.rolling(20).mean().shift(1)
  data["breakout_volume_ratio"] = volume / data["avg_volume20_prev"]
  data["pullback_volume_ratio"] = volume.rolling(3).mean() / volume.rolling(20).mean().shift(3)
  data["high_close20"] = close.rolling(20).max()
  data["max_return_10d_30d"] = (close / close.shift(10) - 1).rolling(30).max()
  return data


def _candidate_rows(frame: pd.DataFrame, rs: pd.DataFrame) -> pd.DataFrame:
  data = _add_features(frame).merge(rs, on=["stock_code", "trade_date"], how="left")
  hard = (
    (data["history_days"] >= 250)
    & ~data["is_st"]
    & (data["return5"] <= 0.35)
    & ~data["three_day_limit_up"]
    & (data["amount20"] > 1e8)
    & (data["close"] > data["ma20"])
    & (data["ma20"] > data["ma60"])
    & (data["ma60"] > data["ma120"])
    & (data["slope60_20"] > 0.03)
    & (data["slope120_20"] > 0.01)
    & (data["near120"] >= 0.90)
    & (data["near60"] >= 0.95)
    & (data["rs_percentile"] >= 0.80)
    & (data["max_drawdown60"] < 0.20)
    & (data["atr_ratio"] < 0.08)
    & (data["trade_date"] >= _OBSERVATION_START)
  )
  candidates = data.loc[hard].copy()
  breakout = (
    (candidates["close"] > candidates["high60_prev"])
    & (candidates["breakout_volume_ratio"] >= 1.50)
  )
  pullback = (
    (candidates["slope20_5"] > 0)
    & (candidates["low"] <= candidates["ma20"] * 1.02)
    & (candidates["close"] >= candidates["ma20"] * 0.99)
    & (candidates["pullback_volume_ratio"] <= 0.90)
    & (candidates["close"] / candidates["high_close20"] >= 0.90)
  )
  candidates["signal_status"] = np.select(
    [breakout, pullback],
    ["BREAKOUT", "PULLBACK"],
    default="WAIT",
  )
  return _add_risk(candidates)


def _add_risk(frame: pd.DataFrame) -> pd.DataFrame:
  flags: list[list[str]] = []
  levels: list[str] = []
  for row in frame.itertuples(index=False):
    current = []
    if row.atr_ratio >= 0.06:
      current.append("HIGH_VOLATILITY")
    if row.max_drawdown60 >= 0.18:
      current.append("NEAR_DRAWDOWN_LIMIT")
    if row.max_return_10d_30d >= 0.60:
      current.append("RECENT_EXTREME_MOMENTUM")
    points = len([flag for flag in current if flag != "RECENT_EXTREME_MOMENTUM"])
    points += 2 if "RECENT_EXTREME_MOMENTUM" in current else 0
    flags.append(current)
    levels.append("NORMAL" if points == 0 else "ELEVATED" if points == 1 else "HIGH")
  frame["risk_flags"] = flags
  frame["risk_level"] = levels
  return frame


def _outcomes(candidates: pd.DataFrame, prices: pd.DataFrame, index: pd.DataFrame) -> list[tuple[Any, ...]]:
  calendar = index.index.to_list()
  positions = {trade_date: position for position, trade_date in enumerate(calendar)}
  price_lookup = prices.set_index("trade_date")
  rows: list[tuple[Any, ...]] = []
  for candidate in candidates.itertuples(index=False):
    rows.extend(_candidate_outcomes(candidate, price_lookup, index, calendar, positions))
  return rows


def _candidate_outcomes(candidate: Any, prices: pd.DataFrame, index: pd.DataFrame, calendar: list[date], positions: dict[date, int]) -> list[tuple[Any, ...]]:
  position = positions.get(candidate.trade_date)
  if position is None or position + 1 >= len(calendar):
    return [_outcome_row(candidate, horizon, status="pending", reason="entry_date_unavailable") for horizon in _HORIZONS]
  entry_date = calendar[position + 1]
  entry = _price_row(prices, entry_date)
  if entry is None or entry["is_suspended"] or entry["open"] <= 0:
    return [_outcome_row(candidate, horizon, entry_date=entry_date, status="skipped", reason="entry_not_tradable") for horizon in _HORIZONS]
  if _is_limit_up(entry, candidate.board):
    return [_outcome_row(candidate, horizon, entry_date=entry_date, status="skipped", reason="entry_limit_up") for horizon in _HORIZONS]
  return [
    _settle_horizon(candidate, horizon, position, entry_date, entry, prices, index, calendar)
    for horizon in _HORIZONS
  ]


def _settle_horizon(candidate: Any, horizon: int, position: int, entry_date: date, entry: pd.Series, prices: pd.DataFrame, index: pd.DataFrame, calendar: list[date]) -> tuple[Any, ...]:
  if position + horizon >= len(calendar):
    return _outcome_row(candidate, horizon, entry_date=entry_date, entry_price=entry["open"], status="pending", reason="future_data_insufficient")
  exit_date = calendar[position + horizon]
  period_dates = calendar[position + 1:position + horizon + 1]
  period = prices.reindex(period_dates)
  exit_row = _price_row(prices, exit_date)
  if exit_row is None or exit_row["is_suspended"] or exit_row["close"] <= 0:
    return _outcome_row(candidate, horizon, entry_date, exit_date, entry["open"], status="skipped", reason="exit_not_tradable")
  if period[["high", "low"]].isna().any(axis=None) or period["is_suspended"].fillna(True).any():
    return _outcome_row(candidate, horizon, entry_date, exit_date, entry["open"], exit_row["close"], status="skipped", reason="holding_window_incomplete")
  benchmark_return = index.at[exit_date, "close"] / index.at[entry_date, "open"] - 1
  entry_adjusted = entry["open"] * entry["adjustment_factor"]
  exit_adjusted = exit_row["close"] * exit_row["adjustment_factor"]
  stock_return = exit_adjusted / entry_adjusted - 1
  mfe = (period["high"] * period["adjustment_factor"]).max() / entry_adjusted - 1
  mae = (period["low"] * period["adjustment_factor"]).min() / entry_adjusted - 1
  return _outcome_row(candidate, horizon, entry_date, exit_date, entry["open"], exit_row["close"], stock_return, benchmark_return, stock_return - benchmark_return, mfe, mae, "completed")


def _price_row(prices: pd.DataFrame, trade_date: date) -> pd.Series | None:
  if trade_date not in prices.index:
    return None
  row = prices.loc[trade_date]
  return row.iloc[-1] if isinstance(row, pd.DataFrame) else row


def _is_limit_up(row: pd.Series, board: str | None) -> bool:
  pre_close = row.get("pre_close")
  close = row.get("close")
  if pd.isna(pre_close) or pd.isna(close) or pre_close <= 0:
    return False
  threshold = 0.30 if board == "北交所" else 0.20 if board in {"创业板", "科创板"} else 0.10
  return round(close / pre_close - 1, 4) >= threshold


def _outcome_row(candidate: Any, horizon: int, entry_date: date | None = None, exit_date: date | None = None, entry_price: float | None = None, exit_price: float | None = None, stock_return: float | None = None, benchmark_return: float | None = None, excess_return: float | None = None, mfe: float | None = None, mae: float | None = None, status: str = "pending", reason: str | None = None) -> tuple[Any, ...]:
  return (candidate.stock_code, candidate.trade_date, candidate.signal_status, horizon, entry_date, exit_date, entry_price, exit_price, stock_return, benchmark_return, excess_return, mfe, mae, status, reason)


def _persist(connection: Connection, run_id: UUID, candidates: pd.DataFrame, outcomes: list[tuple[Any, ...]]) -> tuple[int, int]:
  with connection.cursor() as cursor:
    signal_count = _copy_signals(cursor, run_id, candidates)
    outcome_count = _copy_outcomes(cursor, run_id, outcomes)
  connection.commit()
  return signal_count, outcome_count


def _copy_signals(cursor: Any, run_id: UUID, candidates: pd.DataFrame) -> int:
  cursor.execute("CREATE TEMP TABLE signal_stage (LIKE model.stock_selection_signal_observation INCLUDING DEFAULTS) ON COMMIT DROP")
  columns = "research_run_id,stock_code,signal_date,signal_status,risk_level,risk_flags,rs_percentile,slope20_5,slope60_20,slope120_20,near60,near120,atr_ratio,max_drawdown60,amount20,breakout_volume_ratio,pullback_volume_ratio,max_return_10d_30d,universe_definition,data_quality_status"
  with cursor.copy(f"COPY signal_stage ({columns}) FROM STDIN") as copy:
    for row in candidates.itertuples(index=False):
      copy.write_row((run_id, row.stock_code, row.trade_date, row.signal_status, row.risk_level, json.dumps(row.risk_flags), row.rs_percentile, row.slope20_5, row.slope60_20, row.slope120_20, row.near60, row.near120, row.atr_ratio, row.max_drawdown60, row.amount20, row.breakout_volume_ratio, row.pullback_volume_ratio, row.max_return_10d_30d, _UNIVERSE, "complete"))
  cursor.execute("INSERT INTO model.stock_selection_signal_observation SELECT * FROM signal_stage ON CONFLICT DO NOTHING")
  return cursor.rowcount


def _copy_outcomes(cursor: Any, run_id: UUID, outcomes: list[tuple[Any, ...]]) -> int:
  cursor.execute("CREATE TEMP TABLE outcome_stage (LIKE model.stock_selection_signal_outcome INCLUDING DEFAULTS) ON COMMIT DROP")
  columns = "research_run_id,stock_code,signal_date,signal_status,horizon_days,entry_date,exit_date,entry_price,exit_price,stock_return,benchmark_return,excess_return,mfe,mae,status,unavailable_reason"
  with cursor.copy(f"COPY outcome_stage ({columns}) FROM STDIN") as copy:
    for row in outcomes:
      copy.write_row((run_id, *row))
  cursor.execute("INSERT INTO model.stock_selection_signal_outcome SELECT * FROM outcome_stage ON CONFLICT DO NOTHING")
  return cursor.rowcount


def _run_batch(connection: Connection, run_id: UUID, batch_id: int, batch_count: int) -> tuple[int, int]:
  prices = _load_prices(connection, batch_id, batch_count)
  codes = prices["stock_code"].drop_duplicates().to_list()
  rs = _load_rs(connection, run_id, codes)
  index = _load_index(connection)
  candidate_frames: list[pd.DataFrame] = []
  outcomes: list[tuple[Any, ...]] = []
  for _, stock_prices in prices.groupby("stock_code", sort=False):
    stock_rs = rs.loc[rs["stock_code"] == stock_prices.iloc[0]["stock_code"]]
    candidates = _candidate_rows(stock_prices, stock_rs)
    candidate_frames.append(candidates)
    outcomes.extend(_outcomes(candidates, stock_prices, index))
  combined = pd.concat(candidate_frames, ignore_index=True) if candidate_frames else pd.DataFrame()
  return _persist(connection, run_id, combined, outcomes)


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--prepare-rs", action="store_true")
  parser.add_argument("--aggregate", action="store_true")
  parser.add_argument("--batch-id", type=int)
  parser.add_argument("--batch-count", type=int, default=20)
  parser.add_argument("--all-batches", action="store_true")
  parser.add_argument("--start-batch", type=int, default=0)
  args = parser.parse_args()
  connection = _connect()
  try:
    if args.prepare_rs:
      print(f"rs_inserted={_prepare_rs(connection, args.run_id)}")
    elif args.aggregate:
      print(f"factor_results={_aggregate(connection, args.run_id)}")
    elif args.all_batches:
      for batch_id in range(args.start_batch, args.batch_count):
        signals, outcomes = _run_batch(connection, args.run_id, batch_id, args.batch_count)
        print(
          f"batch={batch_id}/{args.batch_count - 1} "
          f"signals_inserted={signals} outcomes_inserted={outcomes}",
          flush=True,
        )
    elif args.batch_id is not None:
      signals, outcomes = _run_batch(connection, args.run_id, args.batch_id, args.batch_count)
      print(f"batch={args.batch_id}/{args.batch_count - 1} signals_inserted={signals} outcomes_inserted={outcomes}")
    else:
      parser.error("one of --prepare-rs or --batch-id is required")
  finally:
    connection.close()


_RS_INSERT_SQL = """
WITH valid_prices AS (
  SELECT p.stock_code,p.trade_date,p.close*factor.cumulative_dr AS close,p.pre_close,p.volume,p.amount,board.board,false AS is_st,
    ROW_NUMBER() OVER (PARTITION BY p.stock_code ORDER BY p.trade_date) AS history_days,
    CASE WHEN p.pre_close>0 AND ROUND((p.close/p.pre_close-1)::numeric,4) >=
      CASE WHEN board.board='北交所' THEN .30 WHEN board.board IN ('创业板','科创板') THEN .20 ELSE .10 END
      THEN 1 ELSE 0 END AS is_limit_up
  FROM market.raw_daily_price p
  JOIN market.stock_instrument_period instrument ON instrument.stock_code=p.stock_code
    AND instrument.listing_date<=p.trade_date
    AND (instrument.delist_date IS NULL OR instrument.delist_date>=p.trade_date)
    AND (instrument.suspension_date IS NULL OR instrument.suspension_date>p.trade_date)
  JOIN market.stock_board_period board ON board.stock_code=p.stock_code
    AND board.effective_start<=p.trade_date
    AND (board.effective_end IS NULL OR board.effective_end>p.trade_date)
  JOIN market.stock_adjustment_factor_daily factor ON factor.stock_code=p.stock_code
    AND factor.trade_date=p.trade_date AND factor.data_source='qmt'
  WHERE NOT COALESCE(p.is_suspended,false)
    AND p.open>0 AND p.high>0 AND p.low>0 AND p.close>0
    AND p.volume IS NOT NULL AND p.amount IS NOT NULL
), features AS (
  SELECT *,close/(LAG(close,5) OVER stock_window)-1 AS return5,
    close/(LAG(close,60) OVER stock_window)-1 AS stock_return60,
    AVG(amount) OVER amount20_window AS amount20,
    SUM(is_limit_up) OVER limit3_window AS limit_up_days3
  FROM valid_prices
  WINDOW stock_window AS (PARTITION BY stock_code ORDER BY trade_date),
    amount20_window AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW),
    limit3_window AS (PARTITION BY stock_code ORDER BY trade_date ROWS BETWEEN 2 PRECEDING AND CURRENT ROW)
), base_eligible AS (
  SELECT stock_code,trade_date,stock_return60
  FROM features
  WHERE history_days>=250 AND NOT is_st AND return5<=.35 AND amount20>1e8
    AND COALESCE(limit_up_days3,0)<3
), index_returns AS (
  SELECT trade_date,close / LAG(close,60) OVER (ORDER BY trade_date) - 1 AS index_return60
  FROM market.raw_daily_index WHERE index_code='000300.SH' AND close>0
), ranked AS (
  SELECT stock.stock_code,stock.trade_date,stock.stock_return60,benchmark.index_return60,
    stock.stock_return60-benchmark.index_return60 AS rs60,
    CUME_DIST() OVER (PARTITION BY stock.trade_date ORDER BY stock.stock_return60-benchmark.index_return60) AS rs_percentile
  FROM base_eligible stock JOIN index_returns benchmark USING (trade_date)
  WHERE stock.trade_date >= %s AND stock.stock_return60 IS NOT NULL AND benchmark.index_return60 IS NOT NULL
)
INSERT INTO model.stock_selection_rs_observation
  (research_run_id,stock_code,trade_date,stock_return60,index_return60,rs60,rs_percentile)
SELECT %s,stock_code,trade_date,stock_return60,index_return60,rs60,rs_percentile FROM ranked
"""


_AGGREGATE_SQL = """
WITH base AS (
  SELECT * FROM model.stock_selection_signal_outcome WHERE research_run_id=%s
), status_counts AS (
  SELECT signal_status,horizon_days,
    COUNT(*) FILTER (WHERE status='pending') AS pending_count,
    COUNT(*) FILTER (WHERE status='skipped') AS skipped_count
  FROM base GROUP BY signal_status,horizon_days
), completed AS (
  SELECT * FROM base WHERE status='completed'
), thresholds AS (
  SELECT signal_status,horizon_days,
    PERCENTILE_CONT(0.10) WITHIN GROUP (ORDER BY excess_return) AS p10
  FROM completed GROUP BY signal_status,horizon_days
), summary AS (
  SELECT c.signal_status,c.horizon_days,COUNT(*) AS sample_count,
    AVG(c.stock_return) AS average_stock_return,
    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY c.stock_return) AS median_stock_return,
    AVG((c.stock_return>0)::int) AS stock_win_rate,
    AVG(c.excess_return) AS average_excess_return,
    PERCENTILE_CONT(0.50) WITHIN GROUP (ORDER BY c.excess_return) AS median_excess_return,
    AVG((c.excess_return>0)::int) AS excess_win_rate,
    AVG(c.mfe) AS average_mfe,AVG(c.mae) AS average_mae,
    AVG(c.excess_return) FILTER (WHERE c.excess_return<=t.p10) AS worst_decile_excess_return
  FROM completed c JOIN thresholds t USING (signal_status,horizon_days)
  GROUP BY c.signal_status,c.horizon_days,t.p10
)
INSERT INTO model.stock_selection_factor_result
  (research_run_id,factor_key,bucket_label,horizon_days,sample_count,
   average_excess_return,median_excess_return,excess_win_rate,average_mfe,average_mae,
   worst_decile_excess_return,average_stock_return,median_stock_return,stock_win_rate,
   pending_count,skipped_count)
SELECT %s,'signal_status',s.signal_status,s.horizon_days,s.sample_count,
  s.average_excess_return,s.median_excess_return,s.excess_win_rate,s.average_mfe,s.average_mae,
  s.worst_decile_excess_return,s.average_stock_return,s.median_stock_return,s.stock_win_rate,
  COALESCE(c.pending_count,0),COALESCE(c.skipped_count,0)
FROM summary s LEFT JOIN status_counts c USING (signal_status,horizon_days)
ON CONFLICT (research_run_id,factor_key,bucket_label,horizon_days) DO UPDATE SET
  sample_count=EXCLUDED.sample_count,
  average_excess_return=EXCLUDED.average_excess_return,
  median_excess_return=EXCLUDED.median_excess_return,
  excess_win_rate=EXCLUDED.excess_win_rate,
  average_mfe=EXCLUDED.average_mfe,
  average_mae=EXCLUDED.average_mae,
  worst_decile_excess_return=EXCLUDED.worst_decile_excess_return,
  average_stock_return=EXCLUDED.average_stock_return,
  median_stock_return=EXCLUDED.median_stock_return,
  stock_win_rate=EXCLUDED.stock_win_rate,
  pending_count=EXCLUDED.pending_count,
  skipped_count=EXCLUDED.skipped_count
"""


if __name__ == "__main__":
  main()
