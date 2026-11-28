"""Persist point-in-time full-universe features for pre-registered parameter studies."""

from __future__ import annotations

import argparse
import json
from datetime import date
from typing import Any
from uuid import UUID

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_signal_research import (
  _OBSERVATION_START,
  _add_risk,
  _add_features,
  _connect,
  _load_prices,
  _load_rs,
)

_VARIANTS: dict[str, dict[str, float]] = {
  "v1_1_baseline": {}, "ma60_slope_2": {"slope60_20": .02},
  "ma60_slope_4": {"slope60_20": .04}, "ma60_slope_5": {"slope60_20": .05},
  "ma120_slope_0": {"slope120_20": 0}, "ma120_slope_2": {"slope120_20": .02},
  "rs60_70": {"rs_percentile": .70}, "rs60_85": {"rs_percentile": .85},
  "rs60_90": {"rs_percentile": .90}, "near60_93": {"near60": .93},
  "near60_97": {"near60": .97}, "near60_98": {"near60": .98},
  "near120_85": {"near120": .85}, "near120_92": {"near120": .92},
  "near120_95": {"near120": .95}, "drawdown60_15": {"max_drawdown60": .15},
  "drawdown60_25": {"max_drawdown60": .25}, "atr_5": {"atr_ratio": .05},
  "atr_6": {"atr_ratio": .06}, "atr_10": {"atr_ratio": .10},
  "breakout_volume_125": {"breakout_volume_ratio": 1.25},
  "breakout_volume_175": {"breakout_volume_ratio": 1.75},
  "breakout_volume_200": {"breakout_volume_ratio": 2.00},
}
_METRICS = (
  "close", "ma20", "ma60", "ma120", "slope20_5", "slope60_20", "slope120_20",
  "near60", "near120", "rs_percentile", "max_drawdown60", "atr_ratio", "amount20",
  "high60_prev", "breakout_volume_ratio", "pullback_volume_ratio", "high_close20",
  "max_return_10d_30d",
)


def _create_run(connection: Connection) -> UUID:
  methodology = {
    "data_stage": "C_counterfactual_feature_replay",
    "source": "raw_daily_price + QMT point-in-time adjustment, ST, board and instrument facts",
    "parameter_policy": "pre_registered_single_variable",
    "variant_count": len(_VARIANTS),
  }
  with connection.cursor() as cursor:
    cursor.execute(
      """INSERT INTO model.stock_selection_research_run
        (study_key,study_version,status,observation_start,observation_end,methodology,limitations)
      VALUES ('trend_strength_counterfactual_features','v1.1-shadow-c1','running',%s,
        (SELECT MAX(trade_date) FROM market.raw_daily_price),%s::jsonb,%s::jsonb)
      RETURNING research_run_id""",
      (_OBSERVATION_START, json.dumps(methodology), json.dumps(["仅保存时点事实；结论须经五窗口聚合和人工复核。"])),
    )
    row = cursor.fetchone()
  connection.commit()
  if row is None:
    raise RuntimeError("无法创建反事实研究运行")
  return row[0]


def _base_mask(data: pd.DataFrame) -> pd.Series:
  return (
    (data["history_days"] >= 250) & ~data["is_st"] & (data["return5"] <= .35)
    & ~data["three_day_limit_up"] & (data["amount20"] > 1e8)
    & (data["trade_date"] >= _OBSERVATION_START)
  )


def _candidate_mask(data: pd.DataFrame, overrides: dict[str, float]) -> pd.Series:
  return (
    (data["close"] > data["ma20"]) & (data["ma20"] > data["ma60"])
    & (data["ma60"] > data["ma120"])
    & (data["slope60_20"] > overrides.get("slope60_20", .03))
    & (data["slope120_20"] > overrides.get("slope120_20", .01))
    & (data["near120"] >= overrides.get("near120", .90))
    & (data["near60"] >= overrides.get("near60", .95))
    & (data["rs_percentile"] >= overrides.get("rs_percentile", .80))
    & (data["max_drawdown60"] < overrides.get("max_drawdown60", .20))
    & (data["atr_ratio"] < overrides.get("atr_ratio", .08))
  )


def _metrics(row: Any) -> dict[str, float | None]:
  return {
    key: None if pd.isna(getattr(row, key)) else float(getattr(row, key))
    for key in _METRICS
  }


def _signal_status(row: Any, breakout_volume_ratio: float = 1.5) -> str:
  if row.close > row.high60_prev and row.breakout_volume_ratio >= breakout_volume_ratio:
    return "BREAKOUT"
  if row.slope20_5 > 0 and row.low <= row.ma20 * 1.02 and row.close >= row.ma20 * .99 and row.pullback_volume_ratio <= .9 and row.close / row.high_close20 >= .9:
    return "PULLBACK"
  return "WAIT"


def _with_risk_levels(data: pd.DataFrame) -> pd.DataFrame:
  enriched = data.copy()
  enriched["risk_level"] = None
  candidates = _add_risk(enriched.loc[enriched["baseline_candidate"]].copy())
  enriched.loc[candidates.index, "risk_level"] = candidates["risk_level"]
  return enriched


def _persist_batch(connection: Connection, run_id: UUID, source_rs_run_id: UUID, batch_id: int, batch_count: int) -> tuple[int, int]:
  prices = _load_prices(connection, batch_id, batch_count)
  rs = _load_rs(connection, source_rs_run_id, prices["stock_code"].drop_duplicates().tolist())
  frames = []
  for _, stock in prices.groupby("stock_code", sort=False):
    features = _add_features(stock)
    frames.append(features)
  data = pd.concat(frames, ignore_index=True).merge(rs, on=["stock_code", "trade_date"], how="left") if frames else pd.DataFrame()
  data = data.loc[_base_mask(data)].copy()
  baseline = _candidate_mask(data, {})
  data["baseline_candidate"] = baseline
  data = _with_risk_levels(data)
  with connection.cursor() as cursor:
    cursor.execute("CREATE TEMP TABLE feature_stage (LIKE model.stock_selection_research_feature_snapshot INCLUDING DEFAULTS) ON COMMIT DROP")
    with cursor.copy("COPY feature_stage (research_run_id,stock_code,trade_date,base_eligible,baseline_candidate,signal_status,risk_level,metrics,exclusion_reasons) FROM STDIN") as copy:
      for row in data.itertuples(index=False):
        status = _signal_status(row) if row.baseline_candidate else None
        copy.write_row((run_id, row.stock_code, row.trade_date, True, bool(row.baseline_candidate), status, row.risk_level, json.dumps(_metrics(row)), "[]"))
    cursor.execute("INSERT INTO model.stock_selection_research_feature_snapshot SELECT * FROM feature_stage ON CONFLICT DO NOTHING")
    feature_count = cursor.rowcount
    cursor.execute("CREATE TEMP TABLE variant_stage (LIKE model.stock_selection_parameter_variant_signal INCLUDING DEFAULTS) ON COMMIT DROP")
    with cursor.copy("COPY variant_stage (research_run_id,variant_key,stock_code,trade_date,candidate,signal_status,exclusion_reasons) FROM STDIN") as copy:
      for key, overrides in _VARIANTS.items():
        for row in data.loc[_candidate_mask(data, overrides)].itertuples(index=False):
          copy.write_row((
            run_id, key, row.stock_code, row.trade_date, True,
            _signal_status(row, overrides.get("breakout_volume_ratio", 1.5)), "[]",
          ))
    cursor.execute("INSERT INTO model.stock_selection_parameter_variant_signal SELECT * FROM variant_stage ON CONFLICT DO NOTHING")
    signal_count = cursor.rowcount
  connection.commit()
  return feature_count, signal_count


def _finish(connection: Connection, run_id: UUID) -> None:
  with connection.cursor() as cursor:
    cursor.execute(
      """UPDATE model.stock_selection_research_run SET status='completed',completed_at=now(),
        observation_end=(SELECT MAX(trade_date) FROM model.stock_selection_research_feature_snapshot WHERE research_run_id=%s)
      WHERE research_run_id=%s""", (run_id, run_id),
    )
  connection.commit()


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--run-id", type=UUID)
  parser.add_argument("--source-rs-run-id", type=UUID, required=True)
  parser.add_argument("--batch-id", type=int)
  parser.add_argument("--batch-count", type=int, default=20)
  parser.add_argument("--all-batches", action="store_true")
  parser.add_argument("--finish", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    run_id = args.run_id or _create_run(connection)
    if args.finish:
      _finish(connection, run_id)
      print(json.dumps({"run_id": str(run_id), "status": "completed"}))
      return
    batches = range(args.batch_count) if args.all_batches else [args.batch_id]
    if args.batch_id is None and not args.all_batches:
      parser.error("one of --batch-id or --all-batches is required")
    for batch_id in batches:
      features, signals = _persist_batch(connection, run_id, args.source_rs_run_id, batch_id, args.batch_count)
      print(json.dumps({"run_id": str(run_id), "batch": batch_id, "features": features, "signals": signals}), flush=True)
  finally:
    connection.close()


if __name__ == "__main__":
  main()
