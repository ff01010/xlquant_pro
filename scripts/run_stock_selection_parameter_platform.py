"""Evaluate stricter V1.1 parameter thresholds on Walk-Forward test windows."""

from __future__ import annotations

import argparse
import json
from datetime import date
from uuid import UUID

from psycopg import Connection

from src.config.env import ASHARE_DB_HOST, ASHARE_DB_NAME, ASHARE_DB_PASSWORD, ASHARE_DB_PORT, ASHARE_DB_USER
from scripts.stock_selection_research_windows import TestWindow, rolling_test_windows


_FIXED_TEST_WINDOWS: tuple[TestWindow, ...] = (
  ("WF1", "2023-08-01", "2024-01-31"), ("WF2", "2024-02-01", "2024-07-31"),
  ("WF3", "2024-08-01", "2025-01-31"), ("WF4", "2025-02-01", "2025-07-31"),
  ("WF5", "2025-08-01", "2026-01-31"),
)
_PARAMETERS = {
  "rs60_min": ("signal.rs_percentile", ">=", (.80, .85, .90, .95), None),
  "ma60_slope_min": ("signal.slope60_20", ">=", (.03, .04, .05, .06), None),
  "near60_min": ("signal.near60", ">=", (.95, .96, .97, .98), None),
  "atr_max": ("signal.atr_ratio", "<=", (.08, .06, .05, .04), None),
  "drawdown60_max": ("signal.max_drawdown60", "<=", (.20, .18, .16, .14), None),
  "breakout_volume_min": ("signal.breakout_volume_ratio", ">=", (1.50, 1.75, 2.00, 2.50), "BREAKOUT"),
  "pullback_volume_max": ("signal.pullback_volume_ratio", "<=", (.90, .85, .80, .75), "PULLBACK"),
  "total_score_min": ("score.total_score", ">=", (50, 60, 70, 80), None),
}


def _connect() -> Connection:
  return Connection.connect(host=ASHARE_DB_HOST, port=ASHARE_DB_PORT, dbname=ASHARE_DB_NAME, user=ASHARE_DB_USER, password=ASHARE_DB_PASSWORD)


def _result(connection: Connection, signal_run: UUID, score_run: UUID, column: str, operator: str, threshold: float, status: str | None, start: str, end: str) -> tuple[object, ...]:
  status_clause = "" if status is None else "AND signal.signal_status=%s"
  query = f"""WITH selected AS (
    SELECT outcome.excess_return FROM model.stock_selection_signal_observation signal
    JOIN model.stock_selection_score_observation score ON score.research_run_id=%s
      AND score.stock_code=signal.stock_code AND score.signal_date=signal.signal_date
    JOIN model.stock_selection_signal_outcome outcome ON outcome.research_run_id=signal.research_run_id
      AND outcome.stock_code=signal.stock_code AND outcome.signal_date=signal.signal_date
      AND outcome.horizon_days=20 AND outcome.status='completed'
    WHERE signal.research_run_id=%s AND signal.signal_date BETWEEN %s::date AND %s::date
      AND {column} {operator} %s {status_clause}
  ), threshold_value AS (
    SELECT PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY excess_return) AS p10 FROM selected
  ) SELECT COUNT(*),AVG(excess_return),PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY excess_return),
    AVG((excess_return>0)::int),AVG(excess_return) FILTER (WHERE excess_return<=(SELECT p10 FROM threshold_value)) FROM selected"""
  values: list[object] = [score_run, signal_run, start, end, threshold]
  if status is not None:
    values.append(status)
  with connection.cursor() as cursor:
    cursor.execute(query, values)
    return cursor.fetchone()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--signal-run-id", type=UUID, required=True)
  parser.add_argument("--score-run-id", type=UUID, required=True)
  parser.add_argument("--as-of", type=date.fromisoformat)
  args = parser.parse_args()
  connection = _connect()
  try:
    test_windows = rolling_test_windows(connection, args.as_of) if args.as_of else _FIXED_TEST_WINDOWS
    rows = []
    for factor_key, (column, operator, thresholds, status) in _PARAMETERS.items():
      for threshold in thresholds:
        for fold_key, start, end in test_windows:
          rows.append((args.run_id, factor_key, threshold, fold_key, *_result(connection, args.signal_run_id, args.score_run_id, column, operator, threshold, status, start, end)))
    with connection.cursor() as cursor:
      cursor.execute("DELETE FROM model.stock_selection_parameter_platform_result WHERE research_run_id=%s", (args.run_id,))
      cursor.executemany("""INSERT INTO model.stock_selection_parameter_platform_result
        (research_run_id,factor_key,threshold,fold_key,sample_count,average_excess_return,median_excess_return,excess_win_rate,worst_decile_excess_return)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""", rows)
      cursor.execute("""UPDATE model.stock_selection_research_run SET status='completed',completed_at=now(),
        methodology=methodology || %s::jsonb WHERE research_run_id=%s""", (json.dumps({"data_stage": "B_point_in_time", "evaluation": "stricter_parameter_platform", "test_window_count": len(test_windows), "horizon_days": 20}), args.run_id))
    connection.commit()
    print(json.dumps({"result_count": len(rows)}))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
