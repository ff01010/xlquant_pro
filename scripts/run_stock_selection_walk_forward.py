"""Persist fixed-window Stage B Walk-Forward diagnostics for trend strength."""

from __future__ import annotations

import argparse
import json
from datetime import date
from uuid import UUID

from psycopg import Connection

from src.config.env import ASHARE_DB_HOST, ASHARE_DB_NAME, ASHARE_DB_PASSWORD, ASHARE_DB_PORT, ASHARE_DB_USER
from scripts.stock_selection_research_windows import Fold, rolling_folds


_FIXED_FOLDS: tuple[Fold, ...] = (
  ("WF1", ("2021-08-02", "2023-01-31"), ("2023-02-01", "2023-07-31"), ("2023-08-01", "2024-01-31")),
  ("WF2", ("2022-02-01", "2023-07-31"), ("2023-08-01", "2024-01-31"), ("2024-02-01", "2024-07-31")),
  ("WF3", ("2022-08-01", "2024-01-31"), ("2024-02-01", "2024-07-31"), ("2024-08-01", "2025-01-31")),
  ("WF4", ("2023-02-01", "2024-07-31"), ("2024-08-01", "2025-01-31"), ("2025-02-01", "2025-07-31")),
  ("WF5", ("2023-08-01", "2025-01-31"), ("2025-02-01", "2025-07-31"), ("2025-08-01", "2026-01-31")),
)


def _connect() -> Connection:
  return Connection.connect(host=ASHARE_DB_HOST, port=ASHARE_DB_PORT, dbname=ASHARE_DB_NAME, user=ASHARE_DB_USER, password=ASHARE_DB_PASSWORD)


def _metrics(connection: Connection, score_run_id: UUID, signal_run_id: UUID, start: str, end: str) -> dict[str, object]:
  with connection.cursor() as cursor:
    cursor.execute(_METRICS_SQL, (
      signal_run_id, score_run_id, start, end,
      signal_run_id, start, end,
    ))
    row = cursor.fetchone()
    columns = [item.name for item in cursor.description]
  return dict(zip(columns, row, strict=True))


def _persist(connection: Connection, run_id: UUID, score_run_id: UUID, signal_run_id: UUID, folds: tuple[Fold, ...]) -> int:
  rows: list[tuple[UUID, str, str, date, date, str]] = []
  for fold_key, *segments in folds:
    for segment, (start, end) in zip(("train", "validation", "test"), segments, strict=True):
      rows.append((run_id, fold_key, segment, date.fromisoformat(start), date.fromisoformat(end), json.dumps(_metrics(connection, score_run_id, signal_run_id, start, end), default=str)))
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_walk_forward_window WHERE research_run_id=%s", (run_id,))
    cursor.executemany("""INSERT INTO model.stock_selection_walk_forward_window
      (research_run_id,fold_key,segment,start_date,end_date,metrics) VALUES (%s,%s,%s,%s,%s,%s::jsonb)""", rows)
    cursor.execute("""UPDATE model.stock_selection_research_run SET status='completed',completed_at=now(),failure_reason=NULL,
      methodology=methodology || %s::jsonb WHERE research_run_id=%s""", (json.dumps({"data_stage": "B_point_in_time", "source_score_run": str(score_run_id), "source_signal_run": str(signal_run_id), "horizon_days": 20, "fold_count": len(folds)}), run_id))
  connection.commit()
  return len(rows)


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", required=True, type=UUID)
  parser.add_argument("--score-run-id", required=True, type=UUID)
  parser.add_argument("--signal-run-id", required=True, type=UUID)
  parser.add_argument("--as-of", type=date.fromisoformat)
  args = parser.parse_args()
  connection = _connect()
  try:
    folds = rolling_folds(connection, args.as_of) if args.as_of else _FIXED_FOLDS
    print(json.dumps({"window_count": _persist(connection, args.run_id, args.score_run_id, args.signal_run_id, folds)}))
  finally:
    connection.close()


_METRICS_SQL = """
WITH scored AS (
  SELECT score.stock_code,score.signal_date,score.score_rank,outcome.excess_return,
    NTILE(10) OVER (PARTITION BY score.signal_date ORDER BY score.total_score DESC,score.score_rank) AS decile
  FROM model.stock_selection_score_observation score JOIN model.stock_selection_signal_outcome outcome
    ON outcome.research_run_id=%s AND outcome.stock_code=score.stock_code AND outcome.signal_date=score.signal_date
    AND outcome.horizon_days=20 AND outcome.status='completed'
  WHERE score.research_run_id=%s AND score.signal_date BETWEEN %s::date AND %s::date
), ranked AS (
  SELECT *,RANK() OVER (PARTITION BY signal_date ORDER BY excess_return DESC) AS outcome_rank FROM scored
), summary AS (
  SELECT COUNT(*) AS sample_count,AVG(excess_return) FILTER (WHERE decile=1) AS top_decile_excess_return,
    AVG(excess_return) FILTER (WHERE decile=10) AS bottom_decile_excess_return,
    AVG((excess_return>0)::int) FILTER (WHERE decile=1) AS top_decile_win_rate,
    PERCENTILE_CONT(.1) WITHIN GROUP (ORDER BY excess_return) FILTER (WHERE decile=1) AS top_decile_p10,
    CORR(score_rank::double precision,outcome_rank::double precision) AS rank_ic
  FROM ranked
), signals AS (
  SELECT signal_status,AVG(excess_return) AS average_excess_return
  FROM model.stock_selection_signal_outcome WHERE research_run_id=%s AND horizon_days=20 AND status='completed'
    AND signal_date BETWEEN %s::date AND %s::date GROUP BY signal_status
)
SELECT summary.*,COALESCE(jsonb_object_agg(signals.signal_status,signals.average_excess_return) FILTER (WHERE signals.signal_status IS NOT NULL),'{}'::jsonb) AS signal_status_excess_return
FROM summary LEFT JOIN signals ON true GROUP BY summary.sample_count,summary.top_decile_excess_return,summary.bottom_decile_excess_return,summary.top_decile_win_rate,summary.top_decile_p10,summary.rank_ic
"""


if __name__ == "__main__":
  main()
