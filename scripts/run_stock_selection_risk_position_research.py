"""Walk-forward research for risk-tier position sizing with fixed D20 exits."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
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
  _FOLDS,
  _latest_source_run,
  run_dynamic_exit_backtest,
)
from scripts.run_stock_selection_segmented_exit_research import (
  _fold,
  _load_segmented_signals,
  classify_market_regime,
)
from scripts.run_stock_selection_signal_research import _connect


@dataclass(frozen=True)
class PositionPolicy:
  key: str
  normal_weight: float
  elevated_weight: float
  high_weight: float

  def weight(self, risk_level: str) -> float:
    return {
      "NORMAL": self.normal_weight,
      "ELEVATED": self.elevated_weight,
      "HIGH": self.high_weight,
    }.get(risk_level, 0.0)


BASELINE_POLICY = PositionPolicy("all_100", 1.0, 1.0, 1.0)
_MIN_TRAINING_CYCLES_PER_REDUCED_TIER = 20


def build_policies() -> tuple[PositionPolicy, ...]:
  policies = [BASELINE_POLICY]
  for elevated_weight in (1.0, 0.75, 0.50):
    for high_weight in (0.75, 0.50, 0.25, 0.0):
      if high_weight > elevated_weight:
        continue
      key = f"normal100_elevated{elevated_weight:.0%}_high{high_weight:.0%}"
      policies.append(PositionPolicy(key, 1.0, elevated_weight, high_weight))
  return tuple(policies)


POLICIES = build_policies()


def apply_position_policy(
  frame: pd.DataFrame, policy: PositionPolicy
) -> pd.DataFrame:
  weighted = frame.copy()
  weighted["position_weight"] = weighted["risk_level"].map(policy.weight)
  weighted["portfolio_return"] = (
    weighted["net_return"] * weighted["position_weight"]
  )
  weighted["portfolio_excess_return"] = (
    weighted["excess_return"] * weighted["position_weight"]
  )
  weighted["weighted_max_drawdown"] = (
    weighted["max_drawdown"] * weighted["position_weight"]
  )
  weighted["policy_key"] = policy.key
  return weighted


def position_metrics(frame: pd.DataFrame) -> dict[str, float | int]:
  if frame.empty:
    return {
      "sample_count": 0,
      "mean_return_contribution": 0.0,
      "median_return_contribution": 0.0,
      "positive_contribution_rate": 0.0,
      "mean_excess_contribution": 0.0,
      "mean_weighted_max_drawdown": 0.0,
      "worst_decile_contribution": 0.0,
      "average_position_weight": 0.0,
    }
  tail_count = max(1, math.ceil(len(frame) * 0.10))
  return {
    "sample_count": len(frame),
    "mean_return_contribution": float(frame["portfolio_return"].mean()),
    "median_return_contribution": float(frame["portfolio_return"].median()),
    "positive_contribution_rate": float((frame["portfolio_return"] > 0).mean()),
    "mean_excess_contribution": float(
      frame["portfolio_excess_return"].mean()
    ),
    "mean_weighted_max_drawdown": float(
      frame["weighted_max_drawdown"].mean()
    ),
    "worst_decile_contribution": float(
      frame.nsmallest(tail_count, "portfolio_return")["portfolio_return"].mean()
    ),
    "average_position_weight": float(frame["position_weight"].mean()),
  }


def metric_delta(
  current: dict[str, float | int], baseline: dict[str, float | int]
) -> dict[str, float]:
  return {
    key: float(current[key]) - float(baseline[key])
    for key in current
    if key != "sample_count"
  }


def _score(delta: dict[str, float]) -> float:
  return (
    delta["mean_return_contribution"]
    + 0.50 * delta["worst_decile_contribution"]
    + 0.25 * delta["mean_weighted_max_drawdown"]
  )


def _eligible(delta: dict[str, float]) -> bool:
  return (
    delta["mean_return_contribution"] >= -0.001
    and delta["worst_decile_contribution"] > 0
    and delta["mean_weighted_max_drawdown"] > 0
  )


def select_position_policy(
  training: pd.DataFrame,
  policies: tuple[PositionPolicy, ...] = POLICIES,
) -> PositionPolicy:
  counts = training["risk_level"].value_counts()
  if any(
    counts.get(tier, 0) < _MIN_TRAINING_CYCLES_PER_REDUCED_TIER
    for tier in ("ELEVATED", "HIGH")
  ):
    return BASELINE_POLICY
  baseline = position_metrics(apply_position_policy(training, BASELINE_POLICY))
  winner = BASELINE_POLICY
  winner_score = 0.0
  for policy in policies:
    if policy == BASELINE_POLICY:
      continue
    current = position_metrics(apply_position_policy(training, policy))
    delta = metric_delta(current, baseline)
    score = _score(delta)
    if _eligible(delta) and score > winner_score:
      winner = policy
      winner_score = score
  return winner


def _fixed_policy_comparison(
  frame: pd.DataFrame, policies: tuple[PositionPolicy, ...]
) -> list[dict[str, object]]:
  baseline = position_metrics(apply_position_policy(frame, BASELINE_POLICY))
  rows = []
  for policy in policies:
    current = position_metrics(apply_position_policy(frame, policy))
    delta = metric_delta(current, baseline)
    fold_deltas: dict[str, dict[str, float]] = {}
    for fold in sorted(frame["fold"].dropna().unique().tolist()):
      fold_frame = frame.loc[frame["fold"] == fold]
      fold_baseline = position_metrics(
        apply_position_policy(fold_frame, BASELINE_POLICY)
      )
      fold_current = position_metrics(apply_position_policy(fold_frame, policy))
      fold_deltas[str(fold)] = metric_delta(fold_current, fold_baseline)
    positive_folds = sum(
      value["mean_return_contribution"] > 0 for value in fold_deltas.values()
    )
    rows.append({
      "policy": asdict(policy),
      "metrics": current,
      "delta": delta,
      "score": _score(delta),
      "positive_return_fold_count": positive_folds,
      "fold_deltas": fold_deltas,
      "passed": (
        policy == BASELINE_POLICY
        or (_eligible(delta) and positive_folds >= 2)
      ),
    })
  return sorted(rows, key=lambda row: float(row["score"]), reverse=True)


def walk_forward_position_research(
  frame: pd.DataFrame,
  policies: tuple[PositionPolicy, ...] = POLICIES,
) -> dict[str, object]:
  fold_keys = [key for key, _, _ in _FOLDS]
  selected_frames: list[pd.DataFrame] = []
  baseline_frames: list[pd.DataFrame] = []
  fold_results = []
  for index in range(1, len(fold_keys)):
    training = frame.loc[frame["fold"].isin(fold_keys[:index])]
    validation = frame.loc[frame["fold"] == fold_keys[index]]
    policy = select_position_policy(training, policies)
    selected = apply_position_policy(validation, policy)
    baseline = apply_position_policy(validation, BASELINE_POLICY)
    selected_frames.append(selected)
    baseline_frames.append(baseline)
    fold_results.append({
      "fold": fold_keys[index],
      "training_folds": fold_keys[:index],
      "selected_policy": asdict(policy),
      "baseline": position_metrics(baseline),
      "policy": position_metrics(selected),
      "delta": metric_delta(position_metrics(selected), position_metrics(baseline)),
    })
  selected_oos = pd.concat(selected_frames, ignore_index=True)
  baseline_oos = pd.concat(baseline_frames, ignore_index=True)
  policy_metrics = position_metrics(selected_oos)
  baseline_metrics = position_metrics(baseline_oos)
  delta = metric_delta(policy_metrics, baseline_metrics)
  positive_folds = sum(
    float(result["delta"]["mean_return_contribution"]) > 0
    for result in fold_results
  )
  return {
    "baseline_oos": baseline_metrics,
    "policy_oos": policy_metrics,
    "delta_oos": delta,
    "positive_return_fold_count": positive_folds,
    "evaluated_fold_count": len(fold_results),
    "passed": _eligible(delta) and positive_folds >= 2,
    "final_policy": asdict(select_position_policy(frame, policies)),
    "fold_results": fold_results,
    "fixed_policy_oos": _fixed_policy_comparison(baseline_oos, policies),
  }


def _tier_metrics(frame: pd.DataFrame) -> dict[str, dict[str, float | int]]:
  return {
    str(tier): position_metrics(apply_position_policy(tier_frame, BASELINE_POLICY))
    for tier, tier_frame in frame.groupby("risk_level", sort=True)
  }


def run_database_research(
  connection: Connection[Any], source_run_id: UUID
) -> dict[str, object]:
  benchmark = _load_index(connection)
  benchmark.index = pd.to_datetime(benchmark.index).date
  signals = classify_market_regime(
    _load_segmented_signals(connection, source_run_id), benchmark
  )
  if set(signals["risk_level"]) - {"NORMAL", "ELEVATED", "HIGH"}:
    raise RuntimeError("风险等级仍有缺失或未知值，停止仓位研究")
  prices = _load_prices(connection, signals["stock_code"].drop_duplicates().tolist())
  prices["trade_date"] = pd.to_datetime(prices["trade_date"]).dt.date
  results = run_dynamic_exit_backtest(
    signals, prices, benchmark, list(benchmark.index), (BASELINE,)
  )
  frame = pd.DataFrame([asdict(result) for result in results])
  frame["fold"] = frame["signal_date"].map(_fold)
  research_frame = frame.loc[frame["fold"].notna()].copy()
  report = walk_forward_position_research(research_frame)
  report.update({
    "source_run_id": str(source_run_id),
    "signal_count": len(signals),
    "cycle_count": len(results),
    "candidate_policy_count": len(POLICIES) - 1,
    "tier_baseline_all_folds": _tier_metrics(research_frame),
    "minimum_training_cycles_per_reduced_tier": (
      _MIN_TRAINING_CYCLES_PER_REDUCED_TIER
    ),
    "holding_rule": "所有已入场仓位固定持有至D20，仅按信号日风险等级缩放初始仓位。",
    "limitations": [
      "收益按每次候选机会的资金贡献计算，减仓后的空闲资金收益按零处理。",
      "未模拟同时持仓上限、资金占用重叠或按组合净值再平衡。",
      "策略只能降低单次风险暴露，不能解决所有风险层共同存在的选股误差。",
    ],
  })
  return report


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
        key: report[key]
        for key in (
          "source_run_id", "cycle_count", "candidate_policy_count",
          "tier_baseline_all_folds", "baseline_oos", "policy_oos",
          "delta_oos", "positive_return_fold_count", "passed",
          "final_policy", "fold_results", "fixed_policy_oos",
          "holding_rule", "limitations",
        )
      }
    print(json.dumps(report, ensure_ascii=False, indent=2))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
