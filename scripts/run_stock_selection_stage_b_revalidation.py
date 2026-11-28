"""Create an immutable Stage B revalidation run from the latest settled data."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import date
from pathlib import Path
from uuid import UUID

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


_OBSERVATION_START = date(2021, 8, 2)
_SCRIPT_DIRECTORY = Path(__file__).parent


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _latest_trade_date(connection: Connection) -> date:
  with connection.cursor() as cursor:
    cursor.execute("""SELECT LEAST(
      (SELECT MAX(trade_date) FROM market.raw_daily_price),
      (SELECT MAX(trade_date) FROM market.raw_daily_index WHERE index_code='000300.SH')
    )""")
    result = cursor.fetchone()[0]
  if result is None:
    raise RuntimeError("没有可用于阶段 B 再验证的完整日线")
  return result


def _create_run(connection: Connection, study_key: str, observation_end: date, methodology: dict[str, object]) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.stock_selection_research_run
        (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
        VALUES (%s,'v1.1-stage-b-monthly','running',%s,%s,%s::jsonb,%s::jsonb)
        RETURNING research_run_id""",
      (
        study_key,
        _OBSERVATION_START,
        observation_end,
        json.dumps(methodology, ensure_ascii=False),
        json.dumps(["参数平台仅提供证据，不会自动修改生产阈值。"], ensure_ascii=False),
      ),
    )
    run_id = cursor.fetchone()[0]
  connection.commit()
  return run_id


def _mark_failed(connection: Connection, run_ids: tuple[UUID, ...], error: Exception) -> None:
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.stock_selection_research_run
        SET status='failed',completed_at=now(),failure_reason=%s
        WHERE research_run_id=ANY(%s) AND status='running'""",
      (str(error)[:2000], list(run_ids)),
    )
  connection.commit()


def _run_script(name: str, *arguments: str) -> None:
  command = [sys.executable, str(_SCRIPT_DIRECTORY / name), *arguments]
  print(json.dumps({"执行": " ".join(command)}, ensure_ascii=False), flush=True)
  subprocess.run(command, check=True)


def _latest_lifecycle_run(connection: Connection, source_signal_run: UUID) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT research_run_id FROM model.stock_selection_research_run
      WHERE study_key='trend_strength_lifecycle_v2' AND status='completed'
        AND methodology->>'source_signal_run_id'=%s
      ORDER BY completed_at DESC LIMIT 1""",
      (str(source_signal_run),),
    )
    row = cursor.fetchone()
  if row is None:
    raise RuntimeError(f"生命周期重放未产生完成运行: {source_signal_run}")
  return row[0]


def _execute_pipeline(signal_run: UUID, score_run: UUID, walk_forward_run: UUID, platform_run: UUID, as_of: date, batch_count: int) -> None:
  signal_id = str(signal_run)
  _run_script("run_stock_selection_signal_research.py", "--run-id", signal_id, "--prepare-rs")
  _run_script(
    "run_stock_selection_signal_research.py",
    "--run-id",
    signal_id,
    "--all-batches",
    "--batch-count",
    str(batch_count),
  )
  _run_script("run_stock_selection_signal_research.py", "--run-id", signal_id, "--aggregate")
  _run_script("run_stock_selection_score_research.py", "--run-id", str(score_run), "--source-run-id", signal_id)
  _run_script(
    "run_stock_selection_walk_forward.py",
    "--run-id",
    str(walk_forward_run),
    "--score-run-id",
    str(score_run),
    "--signal-run-id",
    signal_id,
    "--as-of",
    as_of.isoformat(),
  )
  _run_script(
    "run_stock_selection_parameter_platform.py",
    "--run-id",
    str(platform_run),
    "--score-run-id",
    str(score_run),
    "--signal-run-id",
    signal_id,
    "--as-of",
    as_of.isoformat(),
  )


def _execute_lifecycle_research(connection: Connection, signal_run: UUID, as_of: date) -> UUID:
  _run_script("run_stock_selection_lifecycle_research.py", "--source-run-id", str(signal_run))
  lifecycle_run = _latest_lifecycle_run(connection, signal_run)
  _run_script(
    "run_stock_selection_lifecycle_walk_forward.py",
    "--source-run-id",
    str(lifecycle_run),
    "--as-of",
    as_of.isoformat(),
  )
  _run_script(
    "run_stock_selection_v12_candidate_platform.py",
    "--source-run-id",
    str(lifecycle_run),
    "--as-of",
    as_of.isoformat(),
  )
  return lifecycle_run


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--as-of", type=date.fromisoformat)
  parser.add_argument("--batch-count", type=int, default=20)
  args = parser.parse_args()
  if args.batch_count < 1:
    parser.error("--batch-count 必须大于 0")
  connection = _connect()
  try:
    observation_end = args.as_of or _latest_trade_date(connection)
    method = {"trigger": "monthly_revalidation", "as_of": observation_end.isoformat()}
    signal_run = _create_run(connection, "trend_strength_signal_point_in_time", observation_end, method)
    score_run = _create_run(connection, "trend_strength_score_point_in_time", observation_end, method)
    walk_forward_run = _create_run(connection, "trend_strength_walk_forward", observation_end, method)
    platform_run = _create_run(connection, "trend_strength_parameter_platform", observation_end, method)
    run_ids = (signal_run, score_run, walk_forward_run, platform_run)
    try:
      _execute_pipeline(signal_run, score_run, walk_forward_run, platform_run, observation_end, args.batch_count)
      lifecycle_run = _execute_lifecycle_research(connection, signal_run, observation_end)
    except Exception as error:
      _mark_failed(connection, run_ids, error)
      raise
    print(json.dumps({
      "状态": "完成",
      "数据截至": observation_end.isoformat(),
      "信号研究运行": str(signal_run),
      "评分研究运行": str(score_run),
      "滚动验证运行": str(walk_forward_run),
      "参数平台运行": str(platform_run),
      "生命周期研究运行": str(lifecycle_run),
    }, ensure_ascii=False))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
