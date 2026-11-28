"""Evaluate observational outcomes for the stock-selection risk layer."""

from __future__ import annotations

import argparse
import json
from uuid import UUID

from psycopg import Connection

from src.config.env import (
  ASHARE_DB_HOST,
  ASHARE_DB_NAME,
  ASHARE_DB_PASSWORD,
  ASHARE_DB_PORT,
  ASHARE_DB_USER,
)


def _connect() -> Connection:
  return Connection.connect(
    host=ASHARE_DB_HOST,
    port=ASHARE_DB_PORT,
    dbname=ASHARE_DB_NAME,
    user=ASHARE_DB_USER,
    password=ASHARE_DB_PASSWORD,
  )


def _clear_run(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_factor_observation WHERE research_run_id=%s", (run_id,))
    cursor.execute("DELETE FROM model.stock_selection_factor_result WHERE research_run_id=%s", (run_id,))
  connection.commit()


def _build(connection: Connection, run_id: UUID, source_run_id: UUID) -> dict[str, int]:
  _clear_run(connection, run_id)
  with connection.cursor() as cursor:
    cursor.execute(_OBSERVATION_SQL, (run_id, source_run_id))
    observations = cursor.rowcount
    cursor.execute(_RESULT_SQL, (source_run_id, run_id, run_id))
    results = cursor.rowcount
    cursor.execute(
      """UPDATE model.stock_selection_research_run
        SET status='completed',completed_at=now(),failure_reason=NULL,
          methodology=methodology || %s::jsonb
        WHERE research_run_id=%s""",
      (json.dumps({
        "data_stage": "A_observational_exchange_delist_covered",
        "universe_coverage": "exchange_delist_covered_2020plus_a_share_only",
        "source_signal_run": str(source_run_id),
        "factor_key": "risk_level",
        "result_factor_key": "risk_level",
      }, ensure_ascii=False), run_id),
    )
  connection.commit()
  return {"factor_observations": observations, "factor_results": results}


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  parser.add_argument("--source-run-id", type=UUID, required=True)
  args = parser.parse_args()
  connection = _connect()
  try:
    print(json.dumps(_build(connection, args.run_id, args.source_run_id), ensure_ascii=False))
  finally:
    connection.close()


_OBSERVATION_SQL = """
INSERT INTO model.stock_selection_factor_observation
  (research_run_id,stock_code,signal_date,factor_key,bucket_label,horizon_days,
   excess_return,mfe,mae,stock_return,benchmark_return)
SELECT %s,outcome.stock_code,outcome.signal_date,'risk_level',observation.risk_level,
  outcome.horizon_days,outcome.excess_return,outcome.mfe,outcome.mae,
  outcome.stock_return,outcome.benchmark_return
FROM model.stock_selection_signal_observation observation
JOIN model.stock_selection_signal_outcome outcome
  ON outcome.research_run_id=observation.research_run_id
  AND outcome.stock_code=observation.stock_code AND outcome.signal_date=observation.signal_date
WHERE observation.research_run_id=%s AND outcome.status='completed'
ON CONFLICT DO NOTHING
"""


_RESULT_SQL = """
WITH outcomes AS (
  SELECT observation.risk_level,outcome.horizon_days,outcome.status
  FROM model.stock_selection_signal_observation observation
  JOIN model.stock_selection_signal_outcome outcome
    ON outcome.research_run_id=observation.research_run_id
    AND outcome.stock_code=observation.stock_code AND outcome.signal_date=observation.signal_date
  WHERE observation.research_run_id=%s
), status_counts AS (
  SELECT risk_level,horizon_days,COUNT(*) FILTER (WHERE status='pending') AS pending_count,
    COUNT(*) FILTER (WHERE status='skipped') AS skipped_count
  FROM outcomes GROUP BY risk_level,horizon_days
), completed AS (
  SELECT bucket_label,horizon_days,stock_return,benchmark_return,excess_return,mfe,mae
  FROM model.stock_selection_factor_observation
  WHERE research_run_id=%s AND factor_key='risk_level'
), thresholds AS (
  SELECT bucket_label,horizon_days,PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY excess_return) AS p10
  FROM completed GROUP BY bucket_label,horizon_days
), summary AS (
  SELECT c.bucket_label,c.horizon_days,COUNT(*) AS sample_count,
    AVG(c.excess_return) AS average_excess_return,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY c.excess_return) AS median_excess_return,
    AVG((c.excess_return>0)::int) AS excess_win_rate,AVG(c.mfe) AS average_mfe,AVG(c.mae) AS average_mae,
    AVG(c.excess_return) FILTER (WHERE c.excess_return<=t.p10) AS worst_decile_excess_return,
    AVG(c.stock_return) AS average_stock_return,
    PERCENTILE_CONT(.5) WITHIN GROUP (ORDER BY c.stock_return) AS median_stock_return,
    AVG((c.stock_return>0)::int) AS stock_win_rate
  FROM completed c JOIN thresholds t USING (bucket_label,horizon_days)
  GROUP BY c.bucket_label,c.horizon_days,t.p10
)
INSERT INTO model.stock_selection_factor_result
  (research_run_id,factor_key,bucket_label,horizon_days,sample_count,
   average_excess_return,median_excess_return,excess_win_rate,average_mfe,average_mae,
   worst_decile_excess_return,average_stock_return,median_stock_return,stock_win_rate,pending_count,skipped_count)
SELECT %s,'risk_level',summary.bucket_label,summary.horizon_days,summary.sample_count,
  summary.average_excess_return,summary.median_excess_return,summary.excess_win_rate,
  summary.average_mfe,summary.average_mae,summary.worst_decile_excess_return,
  summary.average_stock_return,summary.median_stock_return,summary.stock_win_rate,
  COALESCE(status_counts.pending_count,0),COALESCE(status_counts.skipped_count,0)
FROM summary LEFT JOIN status_counts
  ON status_counts.risk_level=summary.bucket_label AND status_counts.horizon_days=summary.horizon_days
"""


if __name__ == "__main__":
  main()
