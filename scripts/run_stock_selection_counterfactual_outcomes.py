"""Settle pre-registered counterfactual signals with one reproducible cost model."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any
from uuid import UUID

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_signal_research import _connect

_HORIZONS = (3, 5, 10, 20)
_FOLDS = (
  ("WF1", date(2023, 8, 1), date(2024, 1, 31)),
  ("WF2", date(2024, 2, 1), date(2024, 7, 31)),
  ("WF3", date(2024, 8, 1), date(2025, 1, 31)),
  ("WF4", date(2025, 2, 1), date(2025, 7, 31)),
  ("WF5", date(2025, 8, 1), date(2026, 1, 31)),
)
_ENTRY_COST = .0008
_EXIT_COST = .0013


def _load_signals(
  connection: Connection, run_id: UUID, batch_id: int | None, batch_count: int,
) -> pd.DataFrame:
  batch_clause = "" if batch_id is None else "AND mod(abs(hashtext(stock_code)), %s)=%s"
  return pd.read_sql_query(
    f"""SELECT variant_key,stock_code,trade_date AS signal_date
      FROM model.stock_selection_parameter_variant_signal
      WHERE research_run_id=%s AND candidate {batch_clause} ORDER BY stock_code,trade_date""",
    connection, params=(run_id,) if batch_id is None else (run_id, batch_count, batch_id),
  )


def _load_prices(connection: Connection, codes: list[str]) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT price.stock_code,price.trade_date,price.open,price.high,price.low,price.close,
        price.pre_close,COALESCE(price.is_suspended,false) AS is_suspended,
        (st.stock_code IS NOT NULL) AS is_st,board.board,factor.cumulative_dr
      FROM market.raw_daily_price AS price
      JOIN market.stock_board_period AS board ON board.stock_code=price.stock_code
        AND board.effective_start<=price.trade_date
        AND (board.effective_end IS NULL OR board.effective_end>price.trade_date)
      JOIN market.stock_adjustment_factor_daily AS factor ON factor.stock_code=price.stock_code
        AND factor.trade_date=price.trade_date AND factor.data_source='qmt'
      LEFT JOIN market.stock_st_daily AS st ON st.stock_code=price.stock_code
        AND st.trade_date=price.trade_date AND st.data_source='qmt'
      WHERE price.stock_code=ANY(%s) ORDER BY price.stock_code,price.trade_date""",
    connection, params=(codes,),
  )


def _load_index(connection: Connection) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT trade_date,open,close FROM market.raw_daily_index
      WHERE index_code='000300.SH' AND open>0 AND close>0 ORDER BY trade_date""", connection,
  ).set_index("trade_date")


def _tradable(row: pd.Series | None, field: str) -> bool:
  return row is not None and not bool(row["is_suspended"]) and float(row[field] or 0) > 0


def _entry_reason(row: pd.Series | None) -> str | None:
  if not _tradable(row, "open"):
    return "next_day_not_tradable"
  if bool(row["is_st"]):
    return "entry_st"
  limit = .30 if row["board"] == "北交所" else .20 if row["board"] in {"创业板", "科创板"} else .10
  if float(row["pre_close"] or 0) > 0 and round(float(row["close"]) / float(row["pre_close"]) - 1, 4) >= limit:
    return "entry_limit_up"
  return None


def _outcome_rows(signal: Any, price: pd.DataFrame, index: pd.DataFrame) -> list[tuple[Any, ...]]:
  calendar = index.index
  position = calendar.get_indexer([signal.signal_date])[0]
  if position < 0 or position + 1 >= len(calendar):
    return [_row(signal, horizon, status="pending", reason="entry_date_unavailable") for horizon in _HORIZONS]
  entry_date = calendar[position + 1]
  lookup = price.set_index("trade_date")
  entry = _price(lookup, entry_date)
  reason = _entry_reason(entry)
  if reason is not None:
    return [_row(signal, horizon, entry_date=entry_date, status="skipped", reason=reason) for horizon in _HORIZONS]
  assert entry is not None
  rows = []
  for horizon in _HORIZONS:
    if position + horizon >= len(calendar):
      rows.append(_row(signal, horizon, entry_date=entry_date, entry_price=float(entry["open"]), status="pending", reason="future_horizon_not_available"))
      continue
    exit_date = calendar[position + horizon]
    path_dates = calendar[position + 1:position + horizon + 1]
    path = price.loc[price["trade_date"].isin(path_dates)]
    exit_row = _price(lookup, exit_date)
    if len(path) != horizon or path["is_suspended"].any() or not _tradable(exit_row, "close"):
      rows.append(_row(signal, horizon, entry_date, exit_date, float(entry["open"]), status="skipped", reason="holding_window_not_tradable"))
      continue
    assert exit_row is not None
    entry_adjusted = float(entry["open"] * entry["cumulative_dr"])
    exit_adjusted = float(exit_row["close"] * exit_row["cumulative_dr"])
    gross = exit_adjusted / entry_adjusted - 1
    net = (1 + gross) * (1 - _EXIT_COST) / (1 + _ENTRY_COST) - 1
    benchmark = float(index.loc[exit_date, "close"] / index.loc[entry_date, "open"] - 1)
    adjusted_close = path["close"] * path["cumulative_dr"]
    drawdown = (adjusted_close / adjusted_close.cummax() - 1).min()
    rows.append(_row(
      signal, horizon, entry_date, exit_date, float(entry["open"]), float(exit_row["close"]), gross, net,
      benchmark, net - benchmark, float((path["high"] * path["cumulative_dr"]).max() / entry_adjusted - 1),
      float((path["low"] * path["cumulative_dr"]).min() / entry_adjusted - 1), float(drawdown), "completed",
    ))
  return rows


def _price(lookup: pd.DataFrame, trade_date: date) -> pd.Series | None:
  if trade_date not in lookup.index:
    return None
  row = lookup.loc[trade_date]
  return row.iloc[-1] if isinstance(row, pd.DataFrame) else row


def _row(signal: Any, horizon: int, entry_date: date | None = None, exit_date: date | None = None, entry_price: float | None = None, exit_price: float | None = None, gross: float | None = None, net: float | None = None, benchmark: float | None = None, excess: float | None = None, mfe: float | None = None, mae: float | None = None, drawdown: float | None = None, status: str = "pending", reason: str | None = None) -> tuple[Any, ...]:
  return (signal.variant_key, signal.stock_code, signal.signal_date, horizon, entry_date, exit_date, entry_price, exit_price, gross, net, benchmark, excess, mfe, mae, drawdown, status, reason)


def _persist(connection: Connection, run_id: UUID, rows: list[tuple[Any, ...]]) -> None:
  with connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE outcome_stage (LIKE model.stock_selection_counterfactual_outcome INCLUDING DEFAULTS) ON COMMIT DROP")
    outcome_columns = "variant_key,stock_code,signal_date,horizon_days,entry_date,exit_date,entry_price,exit_price,gross_return,net_return,benchmark_return,excess_return,mfe,mae,max_holding_drawdown,status,unavailable_reason"
    columns = f"research_run_id,{outcome_columns}"
    with cursor.copy(f"COPY outcome_stage ({columns}) FROM STDIN") as copy:
      for row in rows:
        copy.write_row((run_id, *row))
    cursor.execute(
      f"""INSERT INTO model.stock_selection_counterfactual_outcome ({columns})
      SELECT {columns} FROM outcome_stage
      ON CONFLICT (research_run_id,variant_key,stock_code,signal_date,horizon_days) DO UPDATE SET
        entry_date=EXCLUDED.entry_date,exit_date=EXCLUDED.exit_date,entry_price=EXCLUDED.entry_price,
        exit_price=EXCLUDED.exit_price,gross_return=EXCLUDED.gross_return,net_return=EXCLUDED.net_return,
        benchmark_return=EXCLUDED.benchmark_return,excess_return=EXCLUDED.excess_return,mfe=EXCLUDED.mfe,
        mae=EXCLUDED.mae,max_holding_drawdown=EXCLUDED.max_holding_drawdown,status=EXCLUDED.status,
        unavailable_reason=EXCLUDED.unavailable_reason""",
    )
  connection.commit()


def _aggregate(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_counterfactual_window_result WHERE research_run_id=%s", (run_id,))
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id))
  connection.commit()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--batch-id", type=int)
  parser.add_argument("--batch-count", type=int, default=20)
  parser.add_argument("--aggregate-only", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    if args.aggregate_only:
      _aggregate(connection, args.run_id)
      return
    signals = _load_signals(connection, args.run_id, args.batch_id, args.batch_count)
    if signals.empty:
      print(json.dumps({"signals": 0, "outcomes": 0, "batch": args.batch_id}))
      return
    index = _load_index(connection)
    prices = _load_prices(connection, signals["stock_code"].drop_duplicates().tolist())
    rows = []
    for _, group in signals.groupby("stock_code", sort=False):
      stock_prices = prices.loc[prices["stock_code"] == group.iloc[0]["stock_code"]]
      for signal in group.itertuples(index=False):
        rows.extend(_outcome_rows(signal, stock_prices, index))
    _persist(connection, args.run_id, rows)
    _aggregate(connection, args.run_id)
    print(json.dumps({"signals": len(signals), "outcomes": len(rows), "batch": args.batch_id}))
  finally:
    connection.close()


_AGGREGATE_SQL = """
WITH folds AS (
  SELECT * FROM (VALUES
    ('WF1'::text,'2023-08-01'::date,'2024-01-31'::date),
    ('WF2','2024-02-01','2024-07-31'),('WF3','2024-08-01','2025-01-31'),
    ('WF4','2025-02-01','2025-07-31'),('WF5','2025-08-01','2026-01-31')
  ) AS value(fold_key,start_date,end_date)
), base AS (
  SELECT outcome.*,folds.fold_key FROM model.stock_selection_counterfactual_outcome AS outcome
  JOIN model.stock_selection_parameter_variant_signal AS signal
    ON signal.research_run_id=outcome.research_run_id AND signal.variant_key=outcome.variant_key
    AND signal.stock_code=outcome.stock_code AND signal.trade_date=outcome.signal_date
  JOIN folds ON outcome.signal_date BETWEEN folds.start_date AND folds.end_date
  WHERE outcome.research_run_id=%s
    AND (outcome.variant_key NOT LIKE 'breakout_volume_%%' OR signal.signal_status='BREAKOUT')
), p10 AS (
  SELECT variant_key,fold_key,horizon_days,PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY net_return) AS value
  FROM base WHERE status='completed' GROUP BY variant_key,fold_key,horizon_days
)
INSERT INTO model.stock_selection_counterfactual_window_result
  (research_run_id,variant_key,fold_key,horizon_days,signal_count,completed_count,skipped_count,
   average_net_return,median_net_return,net_win_rate,average_excess_return,excess_win_rate,
   worst_decile_net_return,average_mfe,average_mae)
SELECT %s,base.variant_key,base.fold_key,base.horizon_days,COUNT(*),
  COUNT(*) FILTER (WHERE base.status='completed'),COUNT(*) FILTER (WHERE base.status='skipped'),
  AVG(base.net_return) FILTER (WHERE base.status='completed'),
  PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY base.net_return) FILTER (WHERE base.status='completed'),
  AVG((base.net_return>0)::int) FILTER (WHERE base.status='completed'),
  AVG(base.excess_return) FILTER (WHERE base.status='completed'),
  AVG((base.excess_return>0)::int) FILTER (WHERE base.status='completed'),
  AVG(base.net_return) FILTER (WHERE base.status='completed' AND base.net_return<=p10.value),
  AVG(base.mfe) FILTER (WHERE base.status='completed'),AVG(base.mae) FILTER (WHERE base.status='completed')
FROM base LEFT JOIN p10 USING (variant_key,fold_key,horizon_days)
GROUP BY base.variant_key,base.fold_key,base.horizon_days,p10.value
"""


if __name__ == "__main__":
  main()
