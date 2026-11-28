"""Reconstruct V2 WAIT lifecycles from immutable point-in-time V1 signals."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any
from uuid import UUID

import numpy as np
import pandas as pd
from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)

_WINDOW_DAYS = 15


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST, port=ASHARE_DB_PORT, dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER, password=ASHARE_DB_PASSWORD,
  )


def _create_run(connection: Connection, source_run_id: UUID) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.stock_selection_research_run
        (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
      SELECT 'trend_strength_lifecycle_v2','v2-research','running',observation_start,observation_end,
        %s::jsonb,%s::jsonb
      FROM model.stock_selection_research_run WHERE research_run_id=%s
      RETURNING research_run_id""",
      (
        json.dumps({
          "source_signal_run_id": str(source_run_id),
          "initial_states": ["WAIT", "PULLBACK"],
          "research_window_trading_days": _WINDOW_DAYS,
          "breakout_definition": "V1.1 close>high60_prev and volume>=avg_volume20_prev*1.5",
          "entry_basis": "first_breakout_next_trading_day_open_adjusted",
        }, ensure_ascii=False),
        json.dumps([
          "15 个交易日是研究窗口，不是已校准生命周期参数。",
          "结果用于特征比较，不自动修改 V1.1。",
        ], ensure_ascii=False),
        source_run_id,
      ),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError(f"未找到已完成的历史信号运行: {source_run_id}")
  return row[0]


def _mark_failed(connection: Connection, run_id: UUID, error: Exception) -> None:
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.stock_selection_research_run
      SET status='failed',completed_at=now(),failure_reason=%s
      WHERE research_run_id=%s AND status='running'""",
      (str(error)[:2000], run_id),
    )
  connection.commit()


def _load_calendar(connection: Connection) -> list[date]:
  frame = pd.read_sql_query(
    """SELECT calendar.trade_date FROM market.dim_trade_calendar AS calendar
      JOIN market.raw_daily_index AS index_price
        ON index_price.trade_date=calendar.trade_date AND index_price.index_code='000300.SH'
      WHERE calendar.is_open AND index_price.open>0 AND index_price.close>0
      ORDER BY calendar.trade_date""",
    connection,
  )
  return [item.date() for item in pd.to_datetime(frame["trade_date"])]


def _load_signals(
  connection: Connection, source_run_id: UUID, batch_id: int, batch_count: int,
) -> pd.DataFrame:
  frame = pd.read_sql_query(
    """SELECT stock_code,signal_date,signal_status,rs_percentile,slope20_5
      FROM model.stock_selection_signal_observation
      WHERE research_run_id=%(run_id)s AND signal_status IN ('WAIT','PULLBACK')
        AND mod(abs(hashtext(stock_code)), %(batch_count)s)=%(batch_id)s
      ORDER BY stock_code,signal_date""",
    connection,
    params={"run_id": source_run_id, "batch_id": batch_id, "batch_count": batch_count},
  )
  frame["signal_date"] = pd.to_datetime(frame["signal_date"]).dt.date
  return frame


def _load_prices(connection: Connection, codes: list[str]) -> pd.DataFrame:
  if not codes:
    return pd.DataFrame()
  frame = pd.read_sql_query(
    """SELECT price.stock_code,price.trade_date,price.open,price.high,price.low,price.close,
        price.volume,price.amount,factor.cumulative_dr AS adjustment_factor,
        (COALESCE(price.is_suspended,false) OR (
          price.open=0 AND price.high=0 AND price.low=0 AND price.volume=0 AND price.amount=0
          AND price.close=price.pre_close AND price.pre_close>0
        ) OR (price.open=0 AND price.high=0 AND price.low=0 AND price.close=0
          AND price.volume=0 AND price.amount=0)) AS is_suspended,
        (st.stock_code IS NOT NULL) AS is_st
      FROM market.raw_daily_price AS price
      JOIN market.stock_adjustment_factor_daily AS factor
        ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date
        AND factor.data_source='qmt'
      LEFT JOIN market.stock_st_daily AS st
        ON st.stock_code=price.stock_code AND st.trade_date=price.trade_date AND st.data_source='qmt'
      WHERE price.stock_code=ANY(%s)
      ORDER BY price.stock_code,price.trade_date""",
    connection,
    params=(codes,),
  )
  frame["trade_date"] = pd.to_datetime(frame["trade_date"]).dt.date
  return frame


def _feature_frame(prices: pd.DataFrame) -> pd.DataFrame:
  valid = prices.loc[
    ~prices["is_suspended"] & ~prices["is_st"]
    & prices[["open", "high", "low", "close", "volume", "amount"]].gt(0).all(axis=1)
  ].copy()
  valid = valid.sort_values("trade_date").set_index("trade_date")
  for field in ("open", "high", "low", "close"):
    valid[field] = valid[field].astype(float) * valid["adjustment_factor"].astype(float)
  close = valid["close"]
  valid["return5"] = close / close.shift(5) - 1
  valid["return10"] = close / close.shift(10) - 1
  valid["return20"] = close / close.shift(20) - 1
  for period in (5, 10, 20, 60, 120):
    valid[f"ma{period}"] = close.rolling(period).mean()
  for days in (3, 5, 10):
    valid[f"ma20_slope_{days}d"] = valid["ma20"] / valid["ma20"].shift(days) - 1
  for period in (10, 20, 60):
    valid[f"distance_to_high{period}"] = close / valid["high"].rolling(period).max()
  valid["high60_prev"] = valid["high"].rolling(60).max().shift(1)
  valid["avg_volume20_prev"] = valid["volume"].rolling(20).mean().shift(1)
  previous = close.shift(1)
  ranges = pd.concat((valid["high"] - valid["low"], (valid["high"] - previous).abs(), (valid["low"] - previous).abs()), axis=1).max(axis=1)
  valid["atr14_ratio"] = ranges.rolling(14).mean() / close
  return valid


def _valid_row(raw: pd.Series | None) -> bool:
  if raw is None or bool(raw["is_suspended"]) or bool(raw["is_st"]):
    return False
  return all(float(raw[field] or 0) > 0 for field in ("open", "high", "low", "close", "volume", "amount"))


def _metrics(row: pd.Series, source: pd.Series) -> dict[str, float | None]:
  fields = [
    "open", "high", "low", "close", "volume", "ma5", "ma10", "ma20", "ma60", "ma120",
    "return5", "return10", "return20", "ma20_slope_3d", "ma20_slope_5d", "ma20_slope_10d",
    "distance_to_high10", "distance_to_high20", "distance_to_high60", "high60_prev",
    "avg_volume20_prev", "atr14_ratio",
  ]
  result = {field: _number(row.get(field)) for field in fields}
  result["rs60_percentile"] = _number(source["rs_percentile"])
  return result


def _number(value: Any) -> float | None:
  return None if value is None or pd.isna(value) else float(value)


def _simulate_signal(
  signal: pd.Series, raw: pd.DataFrame, features: pd.DataFrame,
  calendar: list[date], positions: dict[date, int], run_id: UUID,
) -> tuple[list[tuple[Any, ...]], tuple[Any, ...]]:
  source_date = signal["signal_date"]
  source_row = features.loc[source_date] if source_date in features.index else None
  source_metrics = {} if source_row is None else _metrics(source_row, signal)
  position = positions.get(source_date)
  if position is None or source_row is None:
    return [], _outcome(signal, run_id, "PENDING", None, None, source_metrics, None, "pending", "source_features_unavailable")
  raw_by_date = raw.set_index("trade_date")
  observations: list[tuple[Any, ...]] = []
  event_type, event_date, days = "EXPIRED", None, None
  for age in range(1, _WINDOW_DAYS + 1):
    if position + age >= len(calendar):
      event_type, days = "PENDING", None
      break
    observed_date = calendar[position + age]
    raw_row = _series_at(raw_by_date, observed_date)
    feature_row = _series_at(features, observed_date)
    if not _valid_row(raw_row) or feature_row is None:
      observations.append(_observation(signal, run_id, observed_date, age, "FAILED", {}))
      event_type, event_date, days = "FAILED", observed_date, age
      break
    metrics = _metrics(feature_row, signal)
    breakout = (
      metrics["high60_prev"] is not None and metrics["avg_volume20_prev"] not in {None, 0}
      and metrics["close"] > metrics["high60_prev"]
      and metrics["volume"] >= metrics["avg_volume20_prev"] * 1.5
    )
    state = "BREAKOUT" if breakout else "WAIT"
    observations.append(_observation(signal, run_id, observed_date, age, state, metrics))
    if breakout:
      event_type, event_date, days = "BREAKOUT", observed_date, age
      break
  returns, status, reason = _breakout_returns(event_date, raw_by_date, features, calendar, positions)
  return observations, _outcome(signal, run_id, event_type, event_date, days, source_metrics, returns, status, reason)


def _series_at(frame: pd.DataFrame, trade_date: date) -> pd.Series | None:
  if trade_date not in frame.index:
    return None
  row = frame.loc[trade_date]
  return row.iloc[-1] if isinstance(row, pd.DataFrame) else row


def _observation(signal: pd.Series, run_id: UUID, trade_date: date, age: int, state: str, metrics: dict[str, Any]) -> tuple[Any, ...]:
  return (run_id, signal["stock_code"], signal["signal_date"], trade_date, signal["signal_status"], age, state, json.dumps(metrics))


def _breakout_returns(
  event_date: date | None, raw: pd.DataFrame, features: pd.DataFrame,
  calendar: list[date], positions: dict[date, int],
) -> tuple[dict[str, float | None] | None, str, str | None]:
  if event_date is None:
    return None, "skipped", "no_breakout"
  position = positions[event_date]
  if position + 10 >= len(calendar):
    return None, "pending", "future_data_insufficient"
  dates = calendar[position + 1:position + 11]
  rows = [_series_at(features, item) for item in dates]
  if any(item is None for item in rows):
    return None, "skipped", "post_breakout_not_tradable"
  entry = rows[0]
  assert entry is not None
  entry_price = float(entry["open"])
  returns = {f"r{days}": float(rows[days - 1]["close"]) / entry_price - 1 for days in (3, 5, 10)}
  returns["mfe10"] = max(float(row["high"]) for row in rows) / entry_price - 1
  returns["mae10"] = min(float(row["low"]) for row in rows) / entry_price - 1
  return returns, "completed", None


def _outcome(
  signal: pd.Series, run_id: UUID, event_type: str, event_date: date | None, days: int | None,
  source_metrics: dict[str, Any], returns: dict[str, float | None] | None, status: str, reason: str | None,
) -> tuple[Any, ...]:
  values = returns or {}
  return (
    run_id, signal["stock_code"], signal["signal_date"], signal["signal_status"], event_type,
    event_date, days, json.dumps(source_metrics), values.get("r3"), values.get("r5"), values.get("r10"),
    values.get("mfe10"), values.get("mae10"), status, reason,
  )


def _persist(connection: Connection, observations: list[tuple[Any, ...]], outcomes: list[tuple[Any, ...]]) -> None:
  with connection.cursor() as cursor:
    if observations:
      with cursor.copy("COPY model.stock_selection_lifecycle_observation (research_run_id,stock_code,source_date,trade_date,initial_signal_status,age_days,state,metrics) FROM STDIN") as copy:
        for row in observations:
          copy.write_row(row)
    if outcomes:
      with cursor.copy("COPY model.stock_selection_lifecycle_outcome (research_run_id,stock_code,source_date,initial_signal_status,event_type,event_date,days_to_event,source_metrics,r3,r5,r10,mfe10,mae10,outcome_status,unavailable_reason) FROM STDIN") as copy:
        for row in outcomes:
          copy.write_row(row)
  connection.commit()


def _run_batch(connection: Connection, run_id: UUID, source_run_id: UUID, batch_id: int, batch_count: int, calendar: list[date], positions: dict[date, int]) -> tuple[int, int]:
  signals = _load_signals(connection, source_run_id, batch_id, batch_count)
  prices = _load_prices(connection, signals["stock_code"].drop_duplicates().to_list())
  observations: list[tuple[Any, ...]] = []
  outcomes: list[tuple[Any, ...]] = []
  for code, source_signals in signals.groupby("stock_code", sort=False):
    raw = prices.loc[prices["stock_code"] == code].copy()
    features = _feature_frame(raw)
    for _, signal in source_signals.iterrows():
      rows, outcome = _simulate_signal(signal, raw, features, calendar, positions, run_id)
      observations.extend(rows)
      outcomes.append(outcome)
  _persist(connection, observations, outcomes)
  return len(observations), len(outcomes)


def _aggregate(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_lifecycle_factor_result WHERE research_run_id=%s", (run_id,))
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id, run_id))
    cursor.execute("UPDATE model.stock_selection_research_run SET status='completed',completed_at=now() WHERE research_run_id=%s", (run_id,))
  connection.commit()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID, required=True)
  parser.add_argument("--batch-count", type=int, default=20)
  args = parser.parse_args()
  if args.batch_count < 1:
    parser.error("--batch-count must be positive")
  connection = _connect()
  try:
    run_id = _create_run(connection, args.source_run_id)
    calendar = _load_calendar(connection)
    positions = {item: index for index, item in enumerate(calendar)}
    for batch_id in range(args.batch_count):
      observations, outcomes = _run_batch(connection, run_id, args.source_run_id, batch_id, args.batch_count, calendar, positions)
      print(json.dumps({"批次": batch_id, "观测": observations, "候选": outcomes}, ensure_ascii=False), flush=True)
    _aggregate(connection, run_id)
    print(json.dumps({"状态": "完成", "研究运行": str(run_id)}, ensure_ascii=False))
  except Exception as error:
    if "run_id" in locals():
      _mark_failed(connection, run_id, error)
    raise
  finally:
    connection.close()


_AGGREGATE_SQL = """
WITH outcome_base AS (
  SELECT *,CASE
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < 0 THEN '小于0'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .005 THEN '0至0.5%%'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .01 THEN '0.5至1%%'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .02 THEN '1至2%%'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric >= .02 THEN '2%%及以上' END AS slope_bucket,
  CASE
    WHEN (source_metrics->>'return20')::numeric < 0 THEN '负收益'
    WHEN (source_metrics->>'return20')::numeric < .05 THEN '0至5%%'
    WHEN (source_metrics->>'return20')::numeric < .15 THEN '5至15%%'
    WHEN (source_metrics->>'return20')::numeric >= .15 THEN '15%%及以上' END AS return20_bucket
  FROM model.stock_selection_lifecycle_outcome WHERE research_run_id=%s AND event_type<>'PENDING'
), grouped AS (
  SELECT 'MA20五日斜率'::text AS factor_key,slope_bucket AS bucket_label,* FROM outcome_base
  UNION ALL SELECT '20日收益',return20_bucket,* FROM outcome_base
  UNION ALL SELECT '初始形态',initial_signal_status,* FROM outcome_base
), outcome_summary AS (
  SELECT factor_key,bucket_label,COUNT(*) AS sample_count,
    COUNT(*) FILTER (WHERE event_type='BREAKOUT') AS breakout_count,
    COUNT(*) FILTER (WHERE event_type='FAILED') AS failed_count,
    COUNT(*) FILTER (WHERE event_type='EXPIRED') AS expired_count,
    AVG(days_to_event) FILTER (WHERE event_type='BREAKOUT') AS average_days_to_breakout,
    AVG(r3) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r3,
    AVG(r5) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r5,
    AVG(r10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r10,
    AVG(mfe10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_mfe10,
    AVG(mae10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_mae10
  FROM grouped WHERE bucket_label IS NOT NULL GROUP BY factor_key,bucket_label
), daily AS (
  SELECT '观察日'::text AS factor_key,('T+' || age_days)::text AS bucket_label,
    COUNT(*) AS sample_count,COUNT(*) FILTER (WHERE state='BREAKOUT') AS breakout_count,
    COUNT(*) FILTER (WHERE state='FAILED') AS failed_count,0::bigint AS expired_count,
    NULL::numeric AS average_days_to_breakout,NULL::numeric AS average_r3,NULL::numeric AS average_r5,
    NULL::numeric AS average_r10,NULL::numeric AS average_mfe10,NULL::numeric AS average_mae10
  FROM model.stock_selection_lifecycle_observation WHERE research_run_id=%s GROUP BY age_days
), results AS (
  SELECT * FROM outcome_summary UNION ALL SELECT * FROM daily
)
INSERT INTO model.stock_selection_lifecycle_factor_result
  (research_run_id,factor_key,bucket_label,sample_count,breakout_count,failed_count,expired_count,
   breakout_rate,average_days_to_breakout,average_r3,average_r5,average_r10,average_mfe10,average_mae10)
SELECT %s,factor_key,bucket_label,sample_count,breakout_count,failed_count,expired_count,
  breakout_count::numeric/NULLIF(sample_count,0),average_days_to_breakout,average_r3,average_r5,
  average_r10,average_mfe10,average_mae10 FROM results
"""


if __name__ == "__main__":
  main()
