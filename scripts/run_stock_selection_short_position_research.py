"""Evaluate short-cycle entry position features within the immutable V1.1 trend pool."""

from __future__ import annotations

import argparse
import json
from datetime import date
from uuid import UUID

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_signal_research import _connect


def _create_run(connection: Connection, source_run_id: UUID) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.stock_selection_research_run
        (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
      SELECT 'trend_strength_short_position','v1.1-short-position','running',observation_start,
        observation_end,%s::jsonb,%s::jsonb
      FROM model.stock_selection_research_run WHERE research_run_id=%s RETURNING research_run_id""",
      (
        json.dumps({"source_research_run_id": str(source_run_id), "scope": "baseline trend candidates only"}),
        json.dumps(["短周期位置只用于研究入场时点，不修改 V1.1 趋势条件。"]), source_run_id,
      ),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError("无法创建短周期位置研究运行")
  return row[0]


def _signals(connection: Connection, source_run_id: UUID) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT stock_code,trade_date AS signal_date FROM model.stock_selection_parameter_variant_signal
      WHERE research_run_id=%s AND variant_key='v1_1_baseline' AND candidate""",
    connection, params=(source_run_id,),
  )


def _prices(connection: Connection, codes: list[str]) -> pd.DataFrame:
  return pd.read_sql_query(
    """SELECT price.stock_code,price.trade_date,price.close,factor.cumulative_dr
      FROM market.raw_daily_price AS price JOIN market.stock_adjustment_factor_daily AS factor
        ON factor.stock_code=price.stock_code AND factor.trade_date=price.trade_date AND factor.data_source='qmt'
      WHERE price.stock_code=ANY(%s) AND price.close>0 ORDER BY price.stock_code,price.trade_date""",
    connection, params=(codes,),
  )


def _features(prices: pd.DataFrame) -> pd.DataFrame:
  data = prices.copy()
  data["adjusted_close"] = data["close"] * data["cumulative_dr"]
  grouped = data.groupby("stock_code", sort=False)["adjusted_close"]
  for days in (5, 10, 20):
    data[f"near_high{days}"] = data["adjusted_close"] / grouped.transform(lambda values: values.rolling(days).max())
    data[f"return{days}"] = grouped.pct_change(days)
  data["ma20"] = grouped.transform(lambda values: values.rolling(20).mean())
  data["distance_ma20"] = data["adjusted_close"] / data["ma20"] - 1
  data["ma20_slope5"] = data["ma20"] / data.groupby("stock_code", sort=False)["ma20"].shift(5) - 1
  return data


def _persist_observations(connection: Connection, run_id: UUID, source_run_id: UUID, rows: pd.DataFrame) -> int:
  columns = "research_run_id,source_research_run_id,stock_code,signal_date,near_high5,near_high10,near_high20,distance_ma20,ma20_slope5,return5,return10,return20"
  with connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE position_stage (LIKE model.stock_selection_short_position_observation INCLUDING DEFAULTS) ON COMMIT DROP")
    with cursor.copy(f"COPY position_stage ({columns}) FROM STDIN") as copy:
      for row in rows.itertuples(index=False):
        copy.write_row((run_id, source_run_id, *row))
    cursor.execute("INSERT INTO model.stock_selection_short_position_observation SELECT * FROM position_stage ON CONFLICT DO NOTHING")
    count = cursor.rowcount
  connection.commit()
  return count


def _aggregate(connection: Connection, run_id: UUID, source_run_id: UUID) -> int:
  with connection.cursor() as cursor:
    cursor.execute("DELETE FROM model.stock_selection_short_position_window_result WHERE research_run_id=%s", (run_id,))
    cursor.execute(_AGGREGATE_SQL, (run_id, run_id, source_run_id))
    count = cursor.rowcount
    cursor.execute("UPDATE model.stock_selection_research_run SET status='completed',completed_at=now() WHERE research_run_id=%s", (run_id,))
  connection.commit()
  return count


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID, required=True)
  parser.add_argument("--run-id", type=UUID)
  parser.add_argument("--aggregate-only", action="store_true")
  args = parser.parse_args()
  connection: Connection = _connect()
  try:
    run_id = args.run_id or _create_run(connection, args.source_run_id)
    if args.aggregate_only:
      print(json.dumps({"research_run_id": str(run_id), "window_results": _aggregate(connection, run_id, args.source_run_id)}))
      return
    signals = _signals(connection, args.source_run_id)
    price_features = _features(_prices(connection, signals["stock_code"].drop_duplicates().tolist()))
    rows = signals.merge(price_features, left_on=["stock_code", "signal_date"], right_on=["stock_code", "trade_date"], how="inner")
    rows = rows[["stock_code", "signal_date", "near_high5", "near_high10", "near_high20", "distance_ma20", "ma20_slope5", "return5", "return10", "return20"]]
    inserted = _persist_observations(connection, run_id, args.source_run_id, rows)
    aggregates = _aggregate(connection, run_id, args.source_run_id)
    print(json.dumps({"research_run_id": str(run_id), "observations": inserted, "window_results": aggregates}))
  finally:
    connection.close()


_AGGREGATE_SQL = """
WITH folds AS (
  SELECT * FROM (VALUES ('WF1'::text,'2023-08-01'::date,'2024-01-31'::date),
    ('WF2','2024-02-01','2024-07-31'),('WF3','2024-08-01','2025-01-31'),
    ('WF4','2025-02-01','2025-07-31'),('WF5','2025-08-01','2026-01-31')) AS value(fold_key,start_date,end_date)
), expanded AS (
  SELECT observation.*,factor.factor_key,factor.bucket_label FROM model.stock_selection_short_position_observation AS observation
  CROSS JOIN LATERAL (VALUES
    ('距5日高点',CASE WHEN near_high5>=.98 THEN '距高点不超过2%%' WHEN near_high5>=.95 THEN '距高点2%%至5%%' ELSE '距高点超过5%%' END),
    ('距10日高点',CASE WHEN near_high10>=.98 THEN '距高点不超过2%%' WHEN near_high10>=.95 THEN '距高点2%%至5%%' ELSE '距高点超过5%%' END),
    ('距20日高点',CASE WHEN near_high20>=.98 THEN '距高点不超过2%%' WHEN near_high20>=.95 THEN '距高点2%%至5%%' ELSE '距高点超过5%%' END),
    ('距MA20偏离',CASE WHEN distance_ma20<=.02 THEN '不超过2%%' WHEN distance_ma20<=.05 THEN '2%%至5%%' ELSE '超过5%%' END),
    ('MA20五日斜率',CASE WHEN ma20_slope5<=0 THEN '不向上' WHEN ma20_slope5<=.005 THEN '0至0.5%%' ELSE '超过0.5%%' END)
  ) AS factor(factor_key,bucket_label)
  WHERE observation.research_run_id=%s
)
INSERT INTO model.stock_selection_short_position_window_result
  (research_run_id,factor_key,bucket_label,fold_key,horizon_days,completed_count,average_net_return,net_win_rate,average_excess_return,average_mfe,average_mae)
SELECT %s,expanded.factor_key,expanded.bucket_label,folds.fold_key,outcome.horizon_days,
  COUNT(*),AVG(outcome.net_return),AVG((outcome.net_return>0)::int),AVG(outcome.excess_return),AVG(outcome.mfe),AVG(outcome.mae)
FROM expanded JOIN model.stock_selection_counterfactual_outcome AS outcome
  ON outcome.research_run_id=%s AND outcome.variant_key='v1_1_baseline' AND outcome.stock_code=expanded.stock_code
  AND outcome.signal_date=expanded.signal_date AND outcome.status='completed'
JOIN folds ON expanded.signal_date BETWEEN folds.start_date AND folds.end_date
GROUP BY expanded.factor_key,expanded.bucket_label,folds.fold_key,outcome.horizon_days
"""


if __name__ == "__main__":
  main()
