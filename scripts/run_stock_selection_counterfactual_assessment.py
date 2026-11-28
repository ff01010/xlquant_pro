"""Classify pre-registered variants from immutable five-window evidence."""

from __future__ import annotations

import argparse
import json
from uuid import UUID

from psycopg import Connection

from scripts.run_stock_selection_signal_research import _connect


def _assess(connection: Connection, run_id: UUID) -> int:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_counterfactual_assessment WHERE research_run_id=%s", (run_id,))
    cursor.execute(_ASSESS_SQL, (run_id, run_id))
    count = cursor.rowcount
  connection.commit()
  return count


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID, required=True)
  args = parser.parse_args()
  connection: Connection = _connect()
  try:
    print(json.dumps({"assessment_count": _assess(connection, args.run_id)}))
  finally:
    connection.close()


_ASSESS_SQL = """
WITH window_compare AS (
  SELECT candidate.variant_key,candidate.horizon_days,candidate.fold_key,
    candidate.completed_count,candidate.average_net_return,candidate.average_excess_return,
    candidate.net_win_rate,candidate.average_mae,candidate.worst_decile_net_return,
    baseline.completed_count AS baseline_completed_count,
    baseline.average_net_return AS baseline_net_return,
    baseline.average_excess_return AS baseline_excess_return,
    baseline.net_win_rate AS baseline_win_rate,baseline.average_mae AS baseline_mae,
    baseline.worst_decile_net_return AS baseline_worst_decile
  FROM model.stock_selection_counterfactual_window_result AS candidate
  JOIN model.stock_selection_counterfactual_window_result AS baseline
    ON baseline.research_run_id=candidate.research_run_id AND baseline.fold_key=candidate.fold_key
    AND baseline.horizon_days=candidate.horizon_days AND baseline.variant_key='v1_1_baseline'
  WHERE candidate.research_run_id=%s
), aggregate AS (
  SELECT variant_key,horizon_days,SUM(baseline_completed_count) AS baseline_completed_count,
    SUM(completed_count) AS candidate_completed_count,
    COUNT(*) FILTER (WHERE average_excess_return>=baseline_excess_return
      AND net_win_rate>=baseline_win_rate AND (average_mae>=baseline_mae
      OR worst_decile_net_return>=baseline_worst_decile)) AS positive_window_count,
    COUNT(*) AS test_window_count,
    AVG(average_net_return-baseline_net_return) AS average_net_return_delta,
    AVG(average_excess_return-baseline_excess_return) AS average_excess_return_delta,
    AVG(net_win_rate-baseline_win_rate) AS net_win_rate_delta,
    AVG(average_mae-baseline_mae) AS average_mae_delta,
    AVG(worst_decile_net_return-baseline_worst_decile) AS worst_decile_net_return_delta
  FROM window_compare
  WHERE variant_key NOT LIKE 'breakout_volume_%%' OR variant_key='v1_1_baseline'
  GROUP BY variant_key,horizon_days
)
INSERT INTO model.stock_selection_counterfactual_assessment
  (research_run_id,variant_key,horizon_days,baseline_completed_count,candidate_completed_count,
   positive_window_count,test_window_count,average_net_return_delta,average_excess_return_delta,
   net_win_rate_delta,average_mae_delta,worst_decile_net_return_delta,assessment_status,assessment_reason)
SELECT %s,variant_key,horizon_days,baseline_completed_count,candidate_completed_count,
  positive_window_count,test_window_count,average_net_return_delta,average_excess_return_delta,
  net_win_rate_delta,average_mae_delta,worst_decile_net_return_delta,
  CASE WHEN variant_key='v1_1_baseline' THEN '正式参数'
    WHEN candidate_completed_count>=baseline_completed_count*.5 AND positive_window_count>=4
      AND average_excess_return_delta>0 AND net_win_rate_delta>=0
      AND (average_mae_delta>=0 OR worst_decile_net_return_delta>=0) THEN '建议人工复核'
    WHEN positive_window_count<2 AND average_excess_return_delta<0 AND net_win_rate_delta<0 THEN '未通过'
    ELSE '证据不足' END,
  CASE WHEN variant_key='v1_1_baseline' THEN '当前正式 V1.1 基线，仅用于对照。'
    WHEN candidate_completed_count<baseline_completed_count*.5 THEN '有效样本不足基线的一半。'
    WHEN positive_window_count>=4 AND average_excess_return_delta>0 AND net_win_rate_delta>=0
      AND (average_mae_delta>=0 OR worst_decile_net_return_delta>=0) THEN '五窗口中至少四窗同时改善收益、胜率与尾部风险，等待人工复核。'
    WHEN positive_window_count<2 AND average_excess_return_delta<0 AND net_win_rate_delta<0 THEN '多数窗口收益与胜率同时弱于基线。'
    ELSE '尚未同时满足跨窗口稳定性、收益、胜率和尾部风险门槛。' END
FROM aggregate
"""


if __name__ == "__main__":
  main()
