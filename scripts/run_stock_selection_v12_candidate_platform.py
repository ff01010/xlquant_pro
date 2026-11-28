"""Evaluate pre-registered V1.2 short-term confirmation candidates."""

from __future__ import annotations

import argparse
import json
from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)
from scripts.stock_selection_research_windows import Fold, rolling_folds


_CANDIDATES: tuple[tuple[str, dict[str, object], str], ...] = (
  ("v11_baseline", {}, "TRUE"),
  ("ma20_slope5_ge_0_5pct", {"ma20_slope5_min": 0.005}, "(source_metrics->>'ma20_slope_5d')::numeric >= .005"),
  ("ma20_slope5_ge_1pct", {"ma20_slope5_min": 0.01}, "(source_metrics->>'ma20_slope_5d')::numeric >= .01"),
  ("return20_ge_0", {"return20_min": 0.0}, "(source_metrics->>'return20')::numeric >= 0"),
  ("slope5_ge_0_5pct_and_return20_ge_0", {"ma20_slope5_min": 0.005, "return20_min": 0.0}, "(source_metrics->>'ma20_slope_5d')::numeric >= .005 AND (source_metrics->>'return20')::numeric >= 0"),
)
_METRIC_FIELDS = ("sample_count", "breakout_count", "breakout_rate", "average_r3", "average_r5", "average_r10", "average_mfe10", "average_mae10")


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
      SELECT 'trend_strength_v12_candidate_platform','v1.2-candidate-research','running',
        observation_start,observation_end,%s::jsonb,%s::jsonb
      FROM model.stock_selection_research_run WHERE research_run_id=%s
      RETURNING research_run_id""",
      (
        json.dumps({"source_lifecycle_run_id": str(source_run_id), "candidates": [key for key, _, _ in _CANDIDATES]}, ensure_ascii=False),
        json.dumps(["候选仅用于研究。未见测试不参与候选选择，且不会自动修改 V1.1。"], ensure_ascii=False),
        source_run_id,
      ),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError(f"未找到生命周期研究运行: {source_run_id}")
  return row[0]


def _metrics(connection: Connection, source_run_id: UUID, start: str, end: str, condition: str) -> dict[str, Any]:
  with connection.cursor() as cursor:
    cursor.execute(_METRICS_SQL.format(condition=condition), (source_run_id, start, end))
    row = cursor.fetchone()
    columns = [item.name for item in cursor.description]
  return {key: float(value) if isinstance(value, Decimal) else value for key, value in zip(columns, row, strict=True)}


def _improves(candidate: dict[str, Any], baseline: dict[str, Any]) -> bool:
  if candidate["sample_count"] < max(50, int(baseline["sample_count"] * .5)):
    return False
  return bool(
    candidate["breakout_rate"] is not None and baseline["breakout_rate"] is not None
    and candidate["average_r5"] is not None and baseline["average_r5"] is not None
    and candidate["breakout_rate"] > baseline["breakout_rate"]
    and candidate["average_r5"] >= baseline["average_r5"]
  )


def _select(train: dict[str, dict[str, Any]], validation: dict[str, dict[str, Any]]) -> tuple[str, str]:
  eligible = [key for key, _, _ in _CANDIDATES[1:] if _improves(train[key], train["v11_baseline"]) and _improves(validation[key], validation["v11_baseline"])]
  if not eligible:
    return "v11_baseline", "训练或验证期未同时改善突破率与R5"
  selected = max(eligible, key=lambda key: (validation[key]["average_r5"] or float("-inf"), validation[key]["breakout_rate"] or float("-inf"), validation[key]["sample_count"]))
  return selected, "训练与验证期均改善突破率和R5，按验证期R5优先"


def _rows(connection: Connection, run_id: UUID, source_run_id: UUID, folds: tuple[Fold, ...]) -> list[tuple[Any, ...]]:
  rows: list[tuple[Any, ...]] = []
  for fold_key, train_period, validation_period, test_period in folds:
    periods = {"train": train_period, "validation": validation_period, "test": test_period}
    results = {segment: {key: _metrics(connection, source_run_id, *period, condition) for key, _, condition in _CANDIDATES} for segment, period in periods.items()}
    selected_key, reason = _select(results["train"], results["validation"])
    for segment, candidates in results.items():
      for key, config, _ in _CANDIDATES:
        metric = candidates[key]
        rows.append((run_id, fold_key, segment, key, json.dumps(config), segment == "test" and key == selected_key, reason if segment == "test" else None, *[metric[field] for field in _METRIC_FIELDS]))
  return rows


def _persist(connection: Connection, run_id: UUID, rows: list[tuple[Any, ...]]) -> None:
  with connection.cursor() as cursor:
    cursor.executemany(
      """INSERT INTO model.stock_selection_v12_candidate_result
        (research_run_id,fold_key,segment,candidate_key,candidate_config,selected_for_test,selection_reason,
         sample_count,breakout_count,breakout_rate,average_r3,average_r5,average_r10,average_mfe10,average_mae10)
      VALUES (%s,%s,%s,%s,%s::jsonb,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
      rows,
    )
    cursor.execute("UPDATE model.stock_selection_research_run SET status='completed',completed_at=now() WHERE research_run_id=%s", (run_id,))
  connection.commit()


def _mark_failed(connection: Connection, run_id: UUID, error: Exception) -> None:
  with connection.cursor() as cursor:
    cursor.execute("UPDATE model.stock_selection_research_run SET status='failed',completed_at=now(),failure_reason=%s WHERE research_run_id=%s", (str(error)[:2000], run_id))
  connection.commit()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", required=True, type=UUID)
  parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 9, 1))
  args = parser.parse_args()
  connection = _connect()
  try:
    run_id = _create_run(connection, args.source_run_id)
    rows = _rows(connection, run_id, args.source_run_id, rolling_folds(connection, args.as_of))
    _persist(connection, run_id, rows)
    print(json.dumps({"状态": "完成", "研究运行": str(run_id), "结果": len(rows)}, ensure_ascii=False))
  except Exception as error:
    if "run_id" in locals():
      _mark_failed(connection, run_id, error)
    raise
  finally:
    connection.close()


_METRICS_SQL = """
SELECT COUNT(*) AS sample_count,COUNT(*) FILTER (WHERE event_type='BREAKOUT') AS breakout_count,
  COUNT(*) FILTER (WHERE event_type='BREAKOUT')::numeric/NULLIF(COUNT(*),0) AS breakout_rate,
  AVG(r3) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r3,
  AVG(r5) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r5,
  AVG(r10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r10,
  AVG(mfe10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_mfe10,
  AVG(mae10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_mae10
FROM model.stock_selection_lifecycle_outcome
WHERE research_run_id=%s AND source_date BETWEEN %s::date AND %s::date
  AND event_type<>'PENDING' AND {condition}
"""


if __name__ == "__main__":
  main()
