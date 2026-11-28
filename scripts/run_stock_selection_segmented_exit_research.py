"""Evaluate one-dimensional, walk-forward dynamic exit policies."""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import date
import json
import math
from typing import Any
from uuid import UUID

import pandas as pd
from psycopg import Connection

from scripts.run_stock_selection_counterfactual_outcomes import (
  _load_index,
  _load_prices,
)
from scripts.run_stock_selection_dynamic_exit_research import (
  BASELINE,
  VARIANTS,
  _FOLDS,
  _latest_source_run,
  _score,
  run_dynamic_exit_backtest,
)
from scripts.run_stock_selection_signal_research import _connect


_DIMENSIONS = ("market_regime", "risk_level", "signal_status")
_MIN_TRAINING_CYCLES = 20


def _load_segmented_signals(
  connection: Connection[Any], run_id: UUID
) -> pd.DataFrame:
  frame = pd.read_sql_query(
    """SELECT signal.stock_code,signal.trade_date AS signal_date,
      signal.signal_status,COALESCE(feature.risk_level,'UNKNOWN') AS risk_level,
      (feature.metrics->>'high60_prev')::numeric AS breakout_level
    FROM model.stock_selection_parameter_variant_signal AS signal
    JOIN model.stock_selection_research_feature_snapshot AS feature
      ON feature.research_run_id=signal.research_run_id
      AND feature.stock_code=signal.stock_code
      AND feature.trade_date=signal.trade_date
    WHERE signal.research_run_id=%s AND signal.variant_key='v1_1_baseline'
      AND signal.candidate
    ORDER BY signal.stock_code,signal.trade_date""",
    connection,
    params=(run_id,),
  )
  frame["signal_date"] = pd.to_datetime(frame["signal_date"]).dt.date
  return frame


def classify_market_regime(
  signals: pd.DataFrame, benchmark: pd.DataFrame
) -> pd.DataFrame:
  classified = signals.copy()
  close = benchmark["close"].astype(float)
  ma20 = close.rolling(20, min_periods=20).mean()
  momentum20 = close / close.shift(20) - 1

  def regime(signal_date: date) -> str:
    if signal_date not in close.index or pd.isna(ma20.loc[signal_date]):
      return "UNKNOWN"
    if close.loc[signal_date] > ma20.loc[signal_date] and momentum20.loc[signal_date] > 0:
      return "STRONG"
    if close.loc[signal_date] < ma20.loc[signal_date] and momentum20.loc[signal_date] < 0:
      return "WEAK"
    return "RANGE"

  classified["market_regime"] = classified["signal_date"].map(regime)
  return classified


def _fold(signal_date: date) -> str | None:
  for key, start, end in _FOLDS:
    if start <= signal_date <= end:
      return key
  return None


def _metrics(frame: pd.DataFrame) -> dict[str, float | int]:
  if frame.empty:
    return {
      "sample_count": 0,
      "mean_net_return": 0.0,
      "median_net_return": 0.0,
      "win_rate": 0.0,
      "mean_excess_return": 0.0,
      "mean_holding_days": 0.0,
      "mean_max_drawdown": 0.0,
      "worst_decile_mean": 0.0,
    }
  tail_count = max(1, math.ceil(len(frame) * 0.10))
  return {
    "sample_count": len(frame),
    "mean_net_return": float(frame["net_return"].mean()),
    "median_net_return": float(frame["net_return"].median()),
    "win_rate": float((frame["net_return"] > 0).mean()),
    "mean_excess_return": float(frame["excess_return"].mean()),
    "mean_holding_days": float(frame["holding_days"].mean()),
    "mean_max_drawdown": float(frame["max_drawdown"].mean()),
    "worst_decile_mean": float(
      frame.nsmallest(tail_count, "net_return")["net_return"].mean()
    ),
  }


def _delta(
  current: dict[str, float | int], baseline: dict[str, float | int]
) -> dict[str, float]:
  return {
    key: float(current[key]) - float(baseline[key])
    for key in current
    if key != "sample_count"
  }


def select_segment_mapping(
  training: pd.DataFrame,
  dimension: str,
  minimum_cycles: int = _MIN_TRAINING_CYCLES,
) -> dict[str, str]:
  mapping: dict[str, str] = {}
  for segment in sorted(training[dimension].dropna().unique().tolist()):
    segment_frame = training.loc[training[dimension] == segment]
    baseline = segment_frame.loc[segment_frame["variant_key"] == BASELINE.key]
    mapping[str(segment)] = BASELINE.key
    if len(baseline) < minimum_cycles:
      continue
    baseline_metrics = _metrics(baseline)
    winner_score = float("-inf")
    for variant_key, candidate in segment_frame.groupby("variant_key"):
      if variant_key == BASELINE.key or len(candidate) != len(baseline):
        continue
      deltas = _delta(_metrics(candidate), baseline_metrics)
      eligible = (
        deltas["mean_net_return"] >= -0.002
        and deltas["worst_decile_mean"] > 0
        and deltas["mean_max_drawdown"] > 0
      )
      score = _score(deltas)
      if eligible and score > winner_score:
        mapping[str(segment)] = str(variant_key)
        winner_score = score
  return mapping


def apply_segment_mapping(
  frame: pd.DataFrame,
  dimension: str,
  mapping: dict[str, str],
) -> pd.DataFrame:
  desired = frame[dimension].astype(str).map(mapping).fillna(BASELINE.key)
  return frame.loc[frame["variant_key"] == desired].copy()


def _walk_forward_dimension(
  frame: pd.DataFrame, dimension: str
) -> dict[str, object]:
  fold_keys = [key for key, _, _ in _FOLDS]
  selected_frames: list[pd.DataFrame] = []
  baseline_frames: list[pd.DataFrame] = []
  fold_results: list[dict[str, object]] = []
  for index in range(1, len(fold_keys)):
    training_folds = fold_keys[:index]
    validation_fold = fold_keys[index]
    training = frame.loc[frame["fold"].isin(training_folds)]
    validation = frame.loc[frame["fold"] == validation_fold]
    mapping = select_segment_mapping(training, dimension)
    selected = apply_segment_mapping(validation, dimension, mapping)
    baseline = validation.loc[validation["variant_key"] == BASELINE.key]
    selected_frames.append(selected)
    baseline_frames.append(baseline)
    fold_results.append({
      "fold": validation_fold,
      "training_folds": training_folds,
      "mapping": mapping,
      "baseline": _metrics(baseline),
      "policy": _metrics(selected),
      "delta": _delta(_metrics(selected), _metrics(baseline)),
    })
  selected_oos = pd.concat(selected_frames, ignore_index=True)
  baseline_oos = pd.concat(baseline_frames, ignore_index=True)
  selected_metrics = _metrics(selected_oos)
  baseline_metrics = _metrics(baseline_oos)
  deltas = _delta(selected_metrics, baseline_metrics)
  positive_folds = sum(
    float(result["delta"]["mean_net_return"]) > 0 for result in fold_results
  )
  passed = (
    deltas["mean_net_return"] >= -0.001
    and deltas["worst_decile_mean"] > 0
    and deltas["mean_max_drawdown"] > 0
    and positive_folds >= 2
  )
  segment_oos: dict[str, dict[str, object]] = {}
  for segment in sorted(baseline_oos[dimension].dropna().unique().tolist()):
    selected_segment = selected_oos.loc[selected_oos[dimension] == segment]
    baseline_segment = baseline_oos.loc[baseline_oos[dimension] == segment]
    segment_delta = _delta(
      _metrics(selected_segment), _metrics(baseline_segment)
    )
    segment_positive_folds = 0
    for fold in fold_keys[1:]:
      selected_fold = selected_segment.loc[selected_segment["fold"] == fold]
      baseline_fold = baseline_segment.loc[baseline_segment["fold"] == fold]
      if (
        not baseline_fold.empty
        and float(_metrics(selected_fold)["mean_net_return"])
        > float(_metrics(baseline_fold)["mean_net_return"])
      ):
        segment_positive_folds += 1
    segment_oos[str(segment)] = {
      "baseline": _metrics(baseline_segment),
      "policy": _metrics(selected_segment),
      "delta": segment_delta,
      "positive_return_fold_count": segment_positive_folds,
      "passed": (
        segment_delta["mean_net_return"] >= -0.001
        and segment_delta["worst_decile_mean"] > 0
        and segment_delta["mean_max_drawdown"] > 0
        and segment_positive_folds >= 2
      ),
    }
  all_folds = frame.loc[frame["fold"].notna()]
  return {
    "dimension": dimension,
    "baseline_oos": baseline_metrics,
    "policy_oos": selected_metrics,
    "delta_oos": deltas,
    "positive_return_fold_count": positive_folds,
    "evaluated_fold_count": len(fold_results),
    "passed": passed,
    "segment_oos": segment_oos,
    "final_mapping": select_segment_mapping(all_folds, dimension),
    "fold_results": fold_results,
  }


def run_database_research(
  connection: Connection[Any], source_run_id: UUID
) -> dict[str, object]:
  benchmark = _load_index(connection)
  benchmark.index = pd.to_datetime(benchmark.index).date
  signals = classify_market_regime(
    _load_segmented_signals(connection, source_run_id), benchmark
  )
  codes = signals["stock_code"].drop_duplicates().tolist()
  prices = _load_prices(connection, codes)
  prices["trade_date"] = pd.to_datetime(prices["trade_date"]).dt.date
  results = run_dynamic_exit_backtest(
    signals, prices, benchmark, list(benchmark.index), VARIANTS
  )
  frame = pd.DataFrame([asdict(result) for result in results])
  frame["fold"] = frame["signal_date"].map(_fold)
  baseline_cycles = frame.loc[
    (frame["variant_key"] == BASELINE.key) & frame["fold"].notna()
  ]
  segment_cycle_counts = {
    dimension: {
      str(key): int(value)
      for key, value in baseline_cycles[dimension].value_counts().items()
    }
    for dimension in _DIMENSIONS
  }
  dimensions: list[dict[str, object]] = []
  for dimension in _DIMENSIONS:
    categories = set(segment_cycle_counts[dimension])
    if dimension == "risk_level" and categories == {"UNKNOWN"}:
      dimensions.append({
        "dimension": dimension,
        "data_available": False,
        "reason": "历史特征快照未保存风险等级，无法进行风险分层验证。",
        "delta_oos": None,
        "passed": False,
        "final_mapping": {},
        "segment_oos": {},
        "fold_results": [],
      })
      continue
    result = _walk_forward_dimension(frame, dimension)
    result["data_available"] = True
    dimensions.append(result)
  return {
    "source_run_id": str(source_run_id),
    "signal_count": len(signals),
    "stock_count": len(codes),
    "cycle_count": len(results) // len(VARIANTS),
    "variant_count": len(VARIANTS),
    "minimum_training_cycles_per_segment": _MIN_TRAINING_CYCLES,
    "segment_cycle_counts": segment_cycle_counts,
    "market_regime_definition": {
      "STRONG": "沪深300收盘高于MA20且20日动量为正",
      "WEAK": "沪深300收盘低于MA20且20日动量为负",
      "RANGE": "其余状态",
    },
    "dimension_results": dimensions,
    "passed_dimensions": [
      result["dimension"] for result in dimensions if result["passed"]
    ],
    "limitations": [
      "每个验证窗口只使用此前窗口选参，样本不足的分层回退至D20。",
      "仅分别验证单一分层维度，不进行三维交叉搜索。",
      "日线成交假设及空闲资金未再投资限制与动态离场基础回测一致。",
    ],
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID)
  parser.add_argument("--compact", action="store_true")
  args = parser.parse_args()
  connection = _connect()
  try:
    source_run_id = args.source_run_id or _latest_source_run(connection)
    report = run_database_research(connection, source_run_id)
    if args.compact:
      report = {
        "source_run_id": report["source_run_id"],
        "cycle_count": report["cycle_count"],
        "segment_cycle_counts": report["segment_cycle_counts"],
        "passed_dimensions": report["passed_dimensions"],
        "dimension_results": [{
          key: result[key]
          for key in (
            "dimension", "data_available", "reason", "delta_oos", "passed",
            "final_mapping", "segment_oos",
          )
          if key in result
        } for result in report["dimension_results"]],
      }
    print(json.dumps(report, ensure_ascii=False, indent=2))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
