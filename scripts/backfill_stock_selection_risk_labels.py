"""Backfill missing point-in-time risk labels from a completed signal study."""

from __future__ import annotations

import argparse
import json
from typing import Any
from uuid import UUID

from psycopg import Connection

from scripts.run_stock_selection_signal_research import _connect


def _latest_source_run(connection: Connection[Any]) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT research_run_id
      FROM model.stock_selection_research_run
      WHERE study_key='trend_strength_signal_point_in_time' AND status='completed'
      ORDER BY observation_end DESC,started_at DESC LIMIT 1"""
    )
    row = cursor.fetchone()
  if row is None:
    raise RuntimeError("没有可用的完整时点信号研究运行")
  return row[0]


def _coverage(connection: Connection[Any], source_run_id: UUID) -> dict[str, int]:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT COUNT(*) AS missing_count,
        COUNT(observation.stock_code) AS matched_count
      FROM model.stock_selection_research_feature_snapshot AS feature
      LEFT JOIN model.stock_selection_signal_observation AS observation
        ON observation.research_run_id=%s
        AND observation.stock_code=feature.stock_code
        AND observation.signal_date=feature.trade_date
      WHERE feature.baseline_candidate AND feature.risk_level IS NULL""",
      (source_run_id,),
    )
    row = cursor.fetchone()
  if row is None:
    raise RuntimeError("无法统计风险标签覆盖率")
  return {"missing_count": row[0], "matched_count": row[1]}


def _apply_backfill(connection: Connection[Any], source_run_id: UUID) -> int:
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.stock_selection_research_feature_snapshot AS feature
      SET risk_level=observation.risk_level,
        metrics=jsonb_set(
          feature.metrics,
          '{max_return_10d_30d}',
          to_jsonb(observation.max_return_10d_30d),
          true
        )
      FROM model.stock_selection_signal_observation AS observation
      WHERE observation.research_run_id=%s
        AND observation.stock_code=feature.stock_code
        AND observation.signal_date=feature.trade_date
        AND feature.baseline_candidate
        AND feature.risk_level IS NULL""",
      (source_run_id,),
    )
    return cursor.rowcount


def backfill_risk_labels(
  connection: Connection[Any], source_run_id: UUID, apply: bool
) -> dict[str, object]:
  coverage = _coverage(connection, source_run_id)
  if coverage["missing_count"] != coverage["matched_count"]:
    connection.rollback()
    raise RuntimeError(
      "风险标签源未能 100% 覆盖缺失快照："
      f"{coverage['matched_count']}/{coverage['missing_count']}"
    )
  updated_count = 0
  if apply:
    updated_count = _apply_backfill(connection, source_run_id)
    if updated_count != coverage["missing_count"]:
      connection.rollback()
      raise RuntimeError(
        f"更新数量异常：预计 {coverage['missing_count']}，实际 {updated_count}"
      )
    connection.commit()
  else:
    connection.rollback()
  return {
    "source_research_run_id": str(source_run_id),
    **coverage,
    "updated_count": updated_count,
    "applied": apply,
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-research-run-id", type=UUID)
  parser.add_argument("--apply", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    source_run_id = args.source_research_run_id or _latest_source_run(connection)
    result = backfill_risk_labels(connection, source_run_id, args.apply)
    print(json.dumps(result, ensure_ascii=False))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
