"""Validate V2 lifecycle evidence in chronological, unseen test windows."""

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
      SELECT 'trend_strength_lifecycle_walk_forward','v2-research-walk-forward','running',
        observation_start,observation_end,%s::jsonb,%s::jsonb
      FROM model.stock_selection_research_run WHERE research_run_id=%s
      RETURNING research_run_id""",
      (
        json.dumps({
          "source_lifecycle_run_id": str(source_run_id),
          "evaluation": "chronological_train_validation_unseen_test",
          "research_only": True,
        }, ensure_ascii=False),
        json.dumps([
          "仅比较 V2 生命周期研究分桶的时间稳定性，不自动修改 V1.1。",
          "测试窗口只使用在该窗口开始前未用于该窗口结论的数据。",
        ], ensure_ascii=False),
        source_run_id,
      ),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError(f"未找到生命周期研究运行: {source_run_id}")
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


def _json_value(value: Any) -> Any:
  if isinstance(value, Decimal):
    return float(value)
  if isinstance(value, date):
    return value.isoformat()
  return value


def _summary(connection: Connection, source_run_id: UUID, start: str, end: str) -> dict[str, Any]:
  with connection.cursor() as cursor:
    cursor.execute(_SUMMARY_SQL, (source_run_id, start, end))
    row = cursor.fetchone()
    columns = [item.name for item in cursor.description]
  return {key: _json_value(value) for key, value in zip(columns, row, strict=True)}


def _buckets(connection: Connection, source_run_id: UUID, start: str, end: str) -> dict[str, list[dict[str, Any]]]:
  with connection.cursor() as cursor:
    cursor.execute(_BUCKET_SQL, (source_run_id, start, end))
    rows = cursor.fetchall()
    columns = [item.name for item in cursor.description]
  result: dict[str, list[dict[str, Any]]] = {}
  for row in rows:
    item = {key: _json_value(value) for key, value in zip(columns, row, strict=True)}
    result.setdefault(str(item.pop("factor_key")), []).append(item)
  return result


def _hazard(connection: Connection, source_run_id: UUID, start: str, end: str) -> list[dict[str, Any]]:
  with connection.cursor() as cursor:
    cursor.execute(_HAZARD_SQL, (source_run_id, source_run_id, start, end))
    rows = cursor.fetchall()
    columns = [item.name for item in cursor.description]
  return [{key: _json_value(value) for key, value in zip(columns, row, strict=True)} for row in rows]


def _metrics(connection: Connection, source_run_id: UUID, start: str, end: str) -> dict[str, Any]:
  return {
    "汇总": _summary(connection, source_run_id, start, end),
    "分桶": _buckets(connection, source_run_id, start, end),
    "逐日条件突破率": _hazard(connection, source_run_id, start, end),
  }


def _persist(connection: Connection, run_id: UUID, source_run_id: UUID, folds: tuple[Fold, ...]) -> int:
  rows: list[tuple[Any, ...]] = []
  for fold_key, *segments in folds:
    for segment, (start, end) in zip(("train", "validation", "test"), segments, strict=True):
      rows.append((
        run_id, fold_key, segment, date.fromisoformat(start), date.fromisoformat(end),
        json.dumps(_metrics(connection, source_run_id, start, end), ensure_ascii=False),
      ))
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_walk_forward_window WHERE research_run_id=%s", (run_id,))
    cursor.executemany(
      """INSERT INTO model.stock_selection_walk_forward_window
        (research_run_id,fold_key,segment,start_date,end_date,metrics)
        VALUES (%s,%s,%s,%s,%s,%s::jsonb)""",
      rows,
    )
    cursor.execute(
      """UPDATE model.stock_selection_research_run SET status='completed',completed_at=now(),
        methodology=methodology || %s::jsonb WHERE research_run_id=%s""",
      (json.dumps({"fold_count": len(folds), "window_count": len(rows)}), run_id),
    )
  connection.commit()
  return len(rows)


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", required=True, type=UUID)
  parser.add_argument("--as-of", type=date.fromisoformat, default=date(2026, 9, 1))
  args = parser.parse_args()
  connection = _connect()
  try:
    run_id = _create_run(connection, args.source_run_id)
    count = _persist(connection, run_id, args.source_run_id, rolling_folds(connection, args.as_of))
    print(json.dumps({"状态": "完成", "研究运行": str(run_id), "窗口": count}, ensure_ascii=False))
  except Exception as error:
    if "run_id" in locals():
      _mark_failed(connection, run_id, error)
    raise
  finally:
    connection.close()


_SUMMARY_SQL = """
SELECT COUNT(*) AS setup_count,
  COUNT(*) FILTER (WHERE event_type='BREAKOUT') AS breakout_count,
  COUNT(*) FILTER (WHERE event_type='FAILED') AS failed_count,
  COUNT(*) FILTER (WHERE event_type='EXPIRED') AS expired_count,
  COUNT(*) FILTER (WHERE event_type='BREAKOUT')::numeric / NULLIF(COUNT(*),0) AS breakout_rate,
  AVG(days_to_event) FILTER (WHERE event_type='BREAKOUT') AS average_days_to_breakout,
  AVG(r3) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r3,
  AVG(r5) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r5,
  AVG(r10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r10
FROM model.stock_selection_lifecycle_outcome
WHERE research_run_id=%s AND source_date BETWEEN %s::date AND %s::date AND event_type<>'PENDING'
"""


_BUCKET_SQL = """
WITH base AS (
  SELECT *,CASE
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < 0 THEN '小于0'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .005 THEN '0至0.5个百分点'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .01 THEN '0.5至1个百分点'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric < .02 THEN '1至2个百分点'
    WHEN (source_metrics->>'ma20_slope_5d')::numeric >= .02 THEN '2个百分点及以上' END AS slope_bucket,
  CASE
    WHEN (source_metrics->>'return20')::numeric < 0 THEN '负收益'
    WHEN (source_metrics->>'return20')::numeric < .05 THEN '0至5个百分点'
    WHEN (source_metrics->>'return20')::numeric < .15 THEN '5至15个百分点'
    WHEN (source_metrics->>'return20')::numeric >= .15 THEN '15个百分点及以上' END AS return20_bucket
  FROM model.stock_selection_lifecycle_outcome
  WHERE research_run_id=%s AND source_date BETWEEN %s::date AND %s::date AND event_type<>'PENDING'
), grouped AS (
  SELECT 'MA20五日斜率'::text AS factor_key,slope_bucket AS bucket_label,* FROM base
  UNION ALL SELECT '20日收益',return20_bucket,* FROM base
)
SELECT factor_key,bucket_label,COUNT(*) AS sample_count,
  COUNT(*) FILTER (WHERE event_type='BREAKOUT') AS breakout_count,
  COUNT(*) FILTER (WHERE event_type='BREAKOUT')::numeric/NULLIF(COUNT(*),0) AS breakout_rate,
  AVG(days_to_event) FILTER (WHERE event_type='BREAKOUT') AS average_days_to_breakout,
  AVG(r3) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r3,
  AVG(r5) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r5,
  AVG(r10) FILTER (WHERE event_type='BREAKOUT' AND outcome_status='completed') AS average_r10
FROM grouped WHERE bucket_label IS NOT NULL
GROUP BY factor_key,bucket_label ORDER BY factor_key,bucket_label
"""


_HAZARD_SQL = """
SELECT observation.age_days,COUNT(*) AS at_risk_count,
  COUNT(*) FILTER (WHERE observation.state='BREAKOUT') AS breakout_count,
  COUNT(*) FILTER (WHERE observation.state='FAILED') AS failed_count,
  COUNT(*) FILTER (WHERE observation.state='BREAKOUT')::numeric/NULLIF(COUNT(*),0) AS breakout_rate
FROM model.stock_selection_lifecycle_observation AS observation
JOIN model.stock_selection_lifecycle_outcome AS outcome
  ON outcome.research_run_id=observation.research_run_id AND outcome.stock_code=observation.stock_code
  AND outcome.source_date=observation.source_date
WHERE observation.research_run_id=%s AND outcome.research_run_id=%s
  AND observation.source_date BETWEEN %s::date AND %s::date AND outcome.event_type<>'PENDING'
GROUP BY observation.age_days ORDER BY observation.age_days
"""


if __name__ == "__main__":
  main()
