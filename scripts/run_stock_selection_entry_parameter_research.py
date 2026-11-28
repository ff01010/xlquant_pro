"""Replay pre-registered entry timing variants for immutable V1.1 signals."""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from typing import Any
from uuid import UUID

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_counterfactual_outcomes import _entry_reason, _load_index, _load_prices
from scripts.run_stock_selection_signal_research import _connect

_HORIZONS = (3, 5, 10, 20)
_ENTRY_COST = .0008
_EXIT_COST = .0013


@dataclass(frozen=True)
class EntryVariant:
  key: str
  family: str
  entry_basis: str = "next_open"
  retest_days: int | None = None
  touch_upper: float | None = None
  close_floor: float | None = None


_VARIANTS = (
  EntryVariant("candidate_next_open", "candidate"),
  EntryVariant("breakout_next_open", "breakout"),
  EntryVariant("pullback_next_open", "pullback"),
  EntryVariant("candidate_same_close_proxy", "candidate", "same_close_proxy"),
  EntryVariant("breakout_same_close_proxy", "breakout", "same_close_proxy"),
  EntryVariant("pullback_same_close_proxy", "pullback", "same_close_proxy"),
  EntryVariant(
    "breakout_retest_5d", "retest",
    retest_days=5, touch_upper=1.02, close_floor=.99,
  ),
  EntryVariant(
    "breakout_retest_5d_same_close_proxy", "retest",
    entry_basis="same_close_proxy", retest_days=5,
    touch_upper=1.02, close_floor=.99,
  ),
  EntryVariant(
    "breakout_retest_3d", "retest",
    retest_days=3, touch_upper=1.02, close_floor=.99,
  ),
  EntryVariant(
    "breakout_retest_10d", "retest",
    retest_days=10, touch_upper=1.02, close_floor=.99,
  ),
  EntryVariant(
    "retest_touch_1pct", "retest",
    retest_days=5, touch_upper=1.01, close_floor=.99,
  ),
  EntryVariant(
    "retest_touch_3pct", "retest",
    retest_days=5, touch_upper=1.03, close_floor=.99,
  ),
  EntryVariant(
    "retest_close_98", "retest",
    retest_days=5, touch_upper=1.02, close_floor=.98,
  ),
  EntryVariant(
    "retest_close_100", "retest",
    retest_days=5, touch_upper=1.02, close_floor=1.00,
  ),
)


def _create_run(connection: Connection, source_run_id: UUID) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.stock_selection_research_run
        (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
      SELECT 'trend_strength_entry_parameter','v1.1-entry-c2','running',observation_start,observation_end,
        %s::jsonb,%s::jsonb FROM model.stock_selection_research_run WHERE research_run_id=%s
      RETURNING research_run_id""",
      (
        json.dumps({
          "source_run_id": str(source_run_id),
          "entry_variants": [item.key for item in _VARIANTS],
          "entry_basis": "next_trading_day_open_after_trigger",
          "costs": {"entry": _ENTRY_COST, "exit": _EXIT_COST},
        }, ensure_ascii=False),
        json.dumps([
          "回踩参数使用单变量对照，不做参数全排列搜索。",
          "尾盘代理使用当日收盘价模拟 14:57 成交，含收盘后信息回看偏差。",
          "结果仅供人工复核，不自动调整 V1.1。",
        ], ensure_ascii=False),
        source_run_id,
      ),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError("未找到历史 V1.1 信号研究运行")
  return row[0]


def _load_signals(connection: Connection, run_id: UUID, batch_id: int | None, batch_count: int) -> pd.DataFrame:
  batch_clause = "" if batch_id is None else "AND mod(abs(hashtext(signal.stock_code)), %s)=%s"
  frame = pd.read_sql_query(
    f"""SELECT signal.stock_code,signal.trade_date AS signal_date,signal.signal_status,
      (feature.metrics->>'high60_prev')::numeric AS breakout_level
    FROM model.stock_selection_parameter_variant_signal AS signal
    JOIN model.stock_selection_research_feature_snapshot AS feature
      ON feature.research_run_id=signal.research_run_id AND feature.stock_code=signal.stock_code
      AND feature.trade_date=signal.trade_date
    WHERE signal.research_run_id=%s AND signal.variant_key='v1_1_baseline' AND signal.candidate
      {batch_clause} ORDER BY signal.stock_code,signal.trade_date""",
    connection,
    params=(run_id,) if batch_id is None else (run_id, batch_count, batch_id),
  )
  frame["signal_date"] = pd.to_datetime(frame["signal_date"]).dt.date
  return frame


def _eligible(variant: EntryVariant, signal: Any) -> bool:
  if variant.family == "candidate":
    return True
  if variant.family == "retest":
    return signal.signal_status == "BREAKOUT"
  return signal.signal_status == variant.family.upper()


def _lookup(frame: pd.DataFrame, trade_date: date) -> pd.Series | None:
  if trade_date not in frame.index:
    return None
  row = frame.loc[trade_date]
  return row.iloc[-1] if isinstance(row, pd.DataFrame) else row


def _trigger_date(variant: EntryVariant, signal: Any, prices: pd.DataFrame, calendar: list[date]) -> tuple[date | None, str | None]:
  if variant.family != "retest":
    return signal.signal_date, None
  if signal.signal_status != "BREAKOUT" or pd.isna(signal.breakout_level):
    return None, "not_applicable"
  position = _calendar_position(calendar, signal.signal_date)
  if position is None:
    return None, "signal_date_unavailable"
  lookup = prices.set_index("trade_date")
  for offset in range(1, int(variant.retest_days or 0) + 1):
    if position + offset >= len(calendar):
      return None, "future_window_unavailable"
    observed = _lookup(lookup, calendar[position + offset])
    if observed is None:
      continue
    level = float(signal.breakout_level)
    if float(observed["low"] or 0) <= level * float(variant.touch_upper) and float(observed["close"] or 0) >= level * float(variant.close_floor):
      return calendar[position + offset], None
  return None, "retest_not_triggered"


def _calendar_position(calendar: list[date], value: date) -> int | None:
  try:
    return calendar.index(value)
  except ValueError:
    return None


def _close_proxy_entry_reason(row: pd.Series | None) -> str | None:
  if row is None or bool(row["is_suspended"]) or float(row["close"] or 0) <= 0:
    return "same_day_not_tradable"
  if bool(row["is_st"]):
    return "entry_st"
  limit = .30 if row["board"] == "北交所" else .20 if row["board"] in {"创业板", "科创板"} else .10
  if float(row["pre_close"] or 0) > 0 and round(float(row["close"]) / float(row["pre_close"]) - 1, 4) >= limit:
    return "entry_limit_up"
  return None


def _outcomes(variant: EntryVariant, signal: Any, prices: pd.DataFrame, index: pd.DataFrame, calendar: list[date]) -> list[tuple[Any, ...]]:
  if not _eligible(variant, signal):
    return []
  trigger_date, trigger_reason = _trigger_date(variant, signal, prices, calendar)
  if trigger_date is None:
    status = "pending" if trigger_reason == "future_window_unavailable" else "untriggered"
    return [_row(variant, signal, horizon, status=status, reason=trigger_reason) for horizon in _HORIZONS]
  trigger_position = _calendar_position(calendar, trigger_date)
  if trigger_position is None or (variant.entry_basis == "next_open" and trigger_position + 1 >= len(calendar)):
    return [_row(variant, signal, horizon, trigger_date, status="pending", reason="entry_date_unavailable") for horizon in _HORIZONS]
  lookup = prices.set_index("trade_date")
  entry_date = trigger_date if variant.entry_basis == "same_close_proxy" else calendar[trigger_position + 1]
  entry = _lookup(lookup, entry_date)
  reason = _close_proxy_entry_reason(entry) if variant.entry_basis == "same_close_proxy" else _entry_reason(entry)
  if reason is not None:
    return [_row(variant, signal, horizon, trigger_date, entry_date, status="skipped", reason=reason) for horizon in _HORIZONS]
  assert entry is not None
  entry_price = float(entry["close"] if variant.entry_basis == "same_close_proxy" else entry["open"])
  rows = []
  for horizon in _HORIZONS:
    exit_position = trigger_position + horizon
    if exit_position >= len(calendar):
      rows.append(_row(variant, signal, horizon, trigger_date, entry_date, entry_price=entry_price, status="pending", reason="future_horizon_not_available"))
      continue
    exit_date = calendar[exit_position]
    path_dates = calendar[trigger_position + 1:exit_position + 1]
    path = prices.loc[prices["trade_date"].isin(path_dates)]
    exit_row = _lookup(lookup, exit_date)
    if (
      len(path) != horizon
      or path["is_suspended"].any()
      or exit_row is None
      or bool(exit_row["is_suspended"])
      or float(exit_row["close"] or 0) <= 0
    ):
      rows.append(_row(variant, signal, horizon, trigger_date, entry_date, exit_date, entry_price, status="skipped", reason="holding_window_not_tradable"))
      continue
    assert exit_row is not None
    entry_adjusted = float(entry_price * entry["cumulative_dr"])
    exit_adjusted = float(exit_row["close"] * exit_row["cumulative_dr"])
    gross = exit_adjusted / entry_adjusted - 1
    net = (1 + gross) * (1 - _EXIT_COST) / (1 + _ENTRY_COST) - 1
    benchmark = float(index.loc[exit_date, "close"] / index.loc[entry_date, "open"] - 1)
    adjusted_close = path["close"] * path["cumulative_dr"]
    rows.append(_row(
      variant, signal, horizon, trigger_date, entry_date, exit_date, entry_price, float(exit_row["close"]),
      net, benchmark, net - benchmark, float((path["high"] * path["cumulative_dr"]).max() / entry_adjusted - 1),
      float((path["low"] * path["cumulative_dr"]).min() / entry_adjusted - 1),
      float((adjusted_close / adjusted_close.cummax() - 1).min()), "completed",
    ))
  return rows


def _row(variant: EntryVariant, signal: Any, horizon: int, trigger_date: date | None = None, entry_date: date | None = None, exit_date: date | None = None, entry_price: float | None = None, exit_price: float | None = None, net: float | None = None, benchmark: float | None = None, excess: float | None = None, mfe: float | None = None, mae: float | None = None, drawdown: float | None = None, status: str = "pending", reason: str | None = None) -> tuple[Any, ...]:
  return (variant.key, signal.stock_code, signal.signal_date, signal.signal_status, horizon, trigger_date, entry_date, exit_date, entry_price, exit_price, net, benchmark, excess, mfe, mae, drawdown, status, reason)


def _persist(connection: Connection, run_id: UUID, rows: list[tuple[Any, ...]]) -> None:
  columns = "research_run_id,entry_variant_key,stock_code,signal_date,signal_status,horizon_days,trigger_date,entry_date,exit_date,entry_price,exit_price,net_return,benchmark_return,excess_return,mfe,mae,max_holding_drawdown,status,unavailable_reason"
  with connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE entry_outcome_stage (LIKE model.stock_selection_entry_parameter_outcome INCLUDING DEFAULTS) ON COMMIT DROP")
    with cursor.copy(f"COPY entry_outcome_stage ({columns}) FROM STDIN") as copy:
      for row in rows:
        copy.write_row((run_id, *row))
    cursor.execute(
      f"""INSERT INTO model.stock_selection_entry_parameter_outcome ({columns}) SELECT {columns} FROM entry_outcome_stage
      ON CONFLICT (research_run_id,entry_variant_key,stock_code,signal_date,horizon_days) DO UPDATE SET
        trigger_date=EXCLUDED.trigger_date,entry_date=EXCLUDED.entry_date,exit_date=EXCLUDED.exit_date,
        entry_price=EXCLUDED.entry_price,exit_price=EXCLUDED.exit_price,net_return=EXCLUDED.net_return,
        benchmark_return=EXCLUDED.benchmark_return,excess_return=EXCLUDED.excess_return,mfe=EXCLUDED.mfe,
        mae=EXCLUDED.mae,max_holding_drawdown=EXCLUDED.max_holding_drawdown,status=EXCLUDED.status,
        unavailable_reason=EXCLUDED.unavailable_reason""",
    )
  connection.commit()


def _aggregate(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_entry_parameter_window_result WHERE research_run_id=%s", (run_id,))
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id))
    cursor.execute("DELETE FROM model.stock_selection_entry_parameter_assessment WHERE research_run_id=%s", (run_id,))
    cursor.execute(_ASSESS_SQL, (run_id, run_id))
    cursor.execute("UPDATE model.stock_selection_research_run SET status='completed',completed_at=now() WHERE research_run_id=%s", (run_id,))
  connection.commit()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID, required=True)
  parser.add_argument("--run-id", type=UUID)
  parser.add_argument("--batch-id", type=int)
  parser.add_argument("--batch-count", type=int, default=40)
  parser.add_argument("--aggregate-only", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    run_id = args.run_id or _create_run(connection, args.source_run_id)
    if args.aggregate_only:
      _aggregate(connection, run_id)
      print(json.dumps({"research_run_id": str(run_id), "status": "completed"}))
      return
    signals = _load_signals(connection, args.source_run_id, args.batch_id, args.batch_count)
    index = _load_index(connection)
    index.index = pd.to_datetime(index.index).date
    calendar = list(index.index)
    prices = _load_prices(connection, signals["stock_code"].drop_duplicates().tolist())
    prices["trade_date"] = pd.to_datetime(prices["trade_date"]).dt.date
    rows: list[tuple[Any, ...]] = []
    for _, group in signals.groupby("stock_code", sort=False):
      stock_prices = prices.loc[prices["stock_code"] == group.iloc[0]["stock_code"]]
      for signal in group.itertuples(index=False):
        for variant in _VARIANTS:
          rows.extend(_outcomes(variant, signal, stock_prices, index, calendar))
    _persist(connection, run_id, rows)
    print(json.dumps({"research_run_id": str(run_id), "signals": len(signals), "outcomes": len(rows), "batch": args.batch_id}))
  except Exception as error:
    if "run_id" in locals():
      with connection.cursor() as cursor:
        cursor.execute("UPDATE model.stock_selection_research_run SET status='failed',completed_at=now(),failure_reason=%s WHERE research_run_id=%s AND status='running'", (str(error)[:2000], run_id))
      connection.commit()
    raise
  finally:
    connection.close()


_AGGREGATE_SQL = """
WITH folds AS (
  SELECT * FROM (VALUES
    ('WF1'::text,'2023-08-01'::date,'2024-01-31'::date),('WF2','2024-02-01','2024-07-31'),
    ('WF3','2024-08-01','2025-01-31'),('WF4','2025-02-01','2025-07-31'),('WF5','2025-08-01','2026-01-31')
  ) AS value(fold_key,start_date,end_date)
), base AS (
  SELECT outcome.*,folds.fold_key FROM model.stock_selection_entry_parameter_outcome AS outcome
  JOIN folds ON outcome.signal_date BETWEEN folds.start_date AND folds.end_date
  WHERE outcome.research_run_id=%s
), p10 AS (
  SELECT entry_variant_key,fold_key,horizon_days,PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY net_return) AS value
  FROM base WHERE status='completed' GROUP BY entry_variant_key,fold_key,horizon_days
)
INSERT INTO model.stock_selection_entry_parameter_window_result
  (research_run_id,entry_variant_key,fold_key,horizon_days,eligible_count,triggered_count,completed_count,skipped_count,untriggered_count,
   average_net_return,median_net_return,net_win_rate,average_excess_return,worst_decile_net_return,average_mfe,average_mae)
SELECT %s,base.entry_variant_key,base.fold_key,base.horizon_days,COUNT(*),
  COUNT(*) FILTER (WHERE base.trigger_date IS NOT NULL),COUNT(*) FILTER (WHERE base.status='completed'),
  COUNT(*) FILTER (WHERE base.status='skipped'),COUNT(*) FILTER (WHERE base.status='untriggered'),
  AVG(base.net_return) FILTER (WHERE base.status='completed'),
  PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY base.net_return) FILTER (WHERE base.status='completed'),
  AVG((base.net_return>0)::int) FILTER (WHERE base.status='completed'),AVG(base.excess_return) FILTER (WHERE base.status='completed'),
  AVG(base.net_return) FILTER (WHERE base.status='completed' AND base.net_return<=p10.value),
  AVG(base.mfe) FILTER (WHERE base.status='completed'),AVG(base.mae) FILTER (WHERE base.status='completed')
FROM base LEFT JOIN p10 USING (entry_variant_key,fold_key,horizon_days)
GROUP BY base.entry_variant_key,base.fold_key,base.horizon_days,p10.value
"""


_ASSESS_SQL = """
WITH comparisons AS (
  SELECT candidate.entry_variant_key,candidate.horizon_days,candidate.fold_key,candidate.completed_count,
    candidate.average_excess_return,candidate.net_win_rate,candidate.average_mae,candidate.worst_decile_net_return,
    baseline.entry_variant_key AS baseline_variant_key,baseline.completed_count AS baseline_completed_count,
    baseline.average_excess_return AS baseline_excess_return,baseline.net_win_rate AS baseline_win_rate,
    baseline.average_mae AS baseline_mae,baseline.worst_decile_net_return AS baseline_worst_decile
  FROM model.stock_selection_entry_parameter_window_result AS candidate
  JOIN model.stock_selection_entry_parameter_window_result AS baseline
    ON baseline.research_run_id=candidate.research_run_id AND baseline.fold_key=candidate.fold_key
    AND baseline.horizon_days=candidate.horizon_days
    AND baseline.entry_variant_key=CASE
      WHEN candidate.entry_variant_key='candidate_same_close_proxy' THEN 'candidate_next_open'
      WHEN candidate.entry_variant_key='breakout_same_close_proxy' THEN 'breakout_next_open'
      WHEN candidate.entry_variant_key='pullback_same_close_proxy' THEN 'pullback_next_open'
      WHEN candidate.entry_variant_key='breakout_retest_5d_same_close_proxy' THEN 'breakout_retest_5d'
      WHEN candidate.entry_variant_key LIKE 'breakout_retest_%%' OR candidate.entry_variant_key LIKE 'retest_%%' THEN 'breakout_retest_5d'
      ELSE candidate.entry_variant_key END
  WHERE candidate.research_run_id=%s
), aggregate AS (
  SELECT entry_variant_key,baseline_variant_key,horizon_days,SUM(baseline_completed_count) AS baseline_completed_count,
    SUM(completed_count) AS candidate_completed_count,
    COUNT(*) FILTER (WHERE average_excess_return>=baseline_excess_return AND net_win_rate>=baseline_win_rate
      AND (average_mae>=baseline_mae OR worst_decile_net_return>=baseline_worst_decile)) AS positive_window_count,
    COUNT(*) AS test_window_count,AVG(average_excess_return-baseline_excess_return) AS excess_delta,
    AVG(net_win_rate-baseline_win_rate) AS win_delta,AVG(average_mae-baseline_mae) AS mae_delta
  FROM comparisons GROUP BY entry_variant_key,baseline_variant_key,horizon_days
)
INSERT INTO model.stock_selection_entry_parameter_assessment
  (research_run_id,entry_variant_key,baseline_variant_key,horizon_days,baseline_completed_count,candidate_completed_count,
   positive_window_count,test_window_count,average_excess_return_delta,net_win_rate_delta,average_mae_delta,assessment_status,assessment_reason)
SELECT %s,entry_variant_key,baseline_variant_key,horizon_days,baseline_completed_count,candidate_completed_count,
  positive_window_count,test_window_count,excess_delta,win_delta,mae_delta,
  CASE WHEN entry_variant_key=baseline_variant_key THEN '观察基准'
    WHEN candidate_completed_count>=50 AND positive_window_count>=4 AND excess_delta>0 AND win_delta>=0 AND mae_delta>=0 THEN '建议人工复核'
    WHEN positive_window_count<2 AND excess_delta<0 AND win_delta<0 THEN '未通过' ELSE '证据不足' END,
  CASE WHEN entry_variant_key=baseline_variant_key THEN '当前研究基准，仅用于同类买点的参数对照。'
    WHEN candidate_completed_count<50 THEN '已结算样本不足 50 条。'
    WHEN positive_window_count>=4 AND excess_delta>0 AND win_delta>=0 AND mae_delta>=0 THEN '五窗口中至少四窗同时改善超额收益、胜率和最大不利波动。'
    WHEN positive_window_count<2 AND excess_delta<0 AND win_delta<0 THEN '多数窗口超额收益与胜率同时弱于同类基准。'
    ELSE '尚未同时满足跨窗口稳定性、收益、胜率和风险门槛。' END
FROM aggregate
"""


if __name__ == "__main__":
  main()
