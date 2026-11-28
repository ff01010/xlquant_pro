"""Compare path-dependent exit rules against the fixed D20 baseline."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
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
from scripts.run_stock_selection_entry_parameter_research import _load_signals
from scripts.run_stock_selection_pyramiding_research import (
  _ENTRY_COST,
  _EXIT_COST,
  _calendar_position,
  _entry_is_tradeable,
  _holding_path_available,
  _price_row,
)
from scripts.run_stock_selection_signal_research import _connect


@dataclass(frozen=True)
class ExitVariant:
  key: str
  hard_stop: float | None = None
  take_profit: float | None = None
  trail_activation: float | None = None
  trailing_drawdown: float | None = None


@dataclass(frozen=True)
class ExitResult:
  variant_key: str
  stock_code: str
  signal_date: date
  signal_status: str
  risk_level: str
  market_regime: str
  entry_date: date
  exit_date: date
  holding_days: int
  exit_reason: str
  net_return: float
  benchmark_return: float
  excess_return: float
  mfe: float
  mae: float
  max_drawdown: float


BASELINE = ExitVariant("baseline_d20")
_FOLDS = (
  ("WF1", date(2023, 8, 1), date(2024, 1, 31)),
  ("WF2", date(2024, 2, 1), date(2024, 7, 31)),
  ("WF3", date(2024, 8, 1), date(2025, 1, 31)),
  ("WF4", date(2025, 2, 1), date(2025, 7, 31)),
  ("WF5", date(2025, 8, 1), date(2026, 1, 31)),
)
_DEVELOPMENT_FOLDS = {"WF1", "WF2", "WF3"}
_VALIDATION_FOLDS = {"WF4", "WF5"}


def build_variants() -> tuple[ExitVariant, ...]:
  hard_stops = (0.04, 0.06, 0.08, 0.10)
  take_profits = (0.08, 0.12, 0.16, 0.20)
  variants = [BASELINE]
  variants.extend(ExitVariant(f"sl_{stop:.0%}", hard_stop=stop) for stop in hard_stops)
  variants.extend(ExitVariant(f"tp_{target:.0%}", take_profit=target) for target in take_profits)
  variants.extend(
    ExitVariant(
      f"bracket_sl_{stop:.0%}_tp_{target:.0%}",
      hard_stop=stop,
      take_profit=target,
    )
    for stop in (0.06, 0.08, 0.10)
    for target in (0.12, 0.16, 0.20)
  )
  variants.extend(
    ExitVariant(
      f"trail_sl_{stop:.0%}_activate_{activation:.0%}_drawdown_{drawdown:.0%}",
      hard_stop=stop,
      trail_activation=activation,
      trailing_drawdown=drawdown,
    )
    for stop in (0.06, 0.08, 0.10)
    for activation in (0.08, 0.12, 0.16)
    for drawdown in (0.04, 0.06, 0.08)
  )
  return tuple(variants)


VARIANTS = build_variants()


def _stop_level(
  variant: ExitVariant,
  entry_price: float,
  prior_peak: float,
) -> tuple[float | None, str | None]:
  hard_level = (
    entry_price * (1 - variant.hard_stop)
    if variant.hard_stop is not None
    else None
  )
  trail_level = None
  if (
    variant.trail_activation is not None
    and variant.trailing_drawdown is not None
    and prior_peak >= entry_price * (1 + variant.trail_activation)
  ):
    trail_level = prior_peak * (1 - variant.trailing_drawdown)
  if trail_level is not None and (hard_level is None or trail_level > hard_level):
    return trail_level, "trailing_stop"
  return hard_level, "hard_stop" if hard_level is not None else None


def _intraday_exit(
  variant: ExitVariant,
  entry_price: float,
  prior_peak: float,
  row: pd.Series,
) -> tuple[float, str] | None:
  factor = float(row["cumulative_dr"])
  open_price = float(row["open"]) * factor
  high_price = float(row["high"]) * factor
  low_price = float(row["low"]) * factor
  stop_level, stop_reason = _stop_level(variant, entry_price, prior_peak)
  target_level = (
    entry_price * (1 + variant.take_profit)
    if variant.take_profit is not None
    else None
  )
  if stop_level is not None and open_price <= stop_level:
    return open_price, str(stop_reason)
  if target_level is not None and open_price >= target_level:
    return open_price, "take_profit"
  stop_hit = stop_level is not None and low_price <= stop_level
  target_hit = target_level is not None and high_price >= target_level
  if stop_hit:
    return float(stop_level), str(stop_reason)
  if target_hit:
    return float(target_level), "take_profit"
  return None


def _path_metrics(
  rows: list[pd.Series],
  entry_price: float,
  exit_offset: int,
  exit_price: float,
  fixed_close_exit: bool,
) -> tuple[float, float, float]:
  observed = rows[:exit_offset] if fixed_close_exit else rows[:exit_offset - 1]
  highs = [float(row["high"] * row["cumulative_dr"]) for row in observed]
  lows = [float(row["low"] * row["cumulative_dr"]) for row in observed]
  if not fixed_close_exit:
    highs.append(exit_price)
    lows.append(exit_price)
  closes = [entry_price] + [
    float(row["close"] * row["cumulative_dr"]) for row in observed
  ]
  if not fixed_close_exit:
    closes.append(exit_price)
  running_peak = closes[0]
  drawdowns: list[float] = []
  for value in closes:
    running_peak = max(running_peak, value)
    drawdowns.append(value / running_peak - 1)
  return max(highs) / entry_price - 1, min(lows) / entry_price - 1, min(drawdowns)


def _variant_result(
  variant: ExitVariant,
  signal: Any,
  entry_date: date,
  path_dates: list[date],
  rows: list[pd.Series],
  benchmark: pd.DataFrame,
) -> ExitResult:
  entry_price = float(rows[0]["open"] * rows[0]["cumulative_dr"])
  prior_peak = entry_price
  exit_price = float(rows[-1]["close"] * rows[-1]["cumulative_dr"])
  exit_offset = len(rows)
  exit_reason = "fixed_d20"
  for offset, row in enumerate(rows, start=1):
    triggered = _intraday_exit(variant, entry_price, prior_peak, row)
    if triggered is not None:
      exit_price, exit_reason = triggered
      exit_offset = offset
      break
    prior_peak = max(prior_peak, float(row["high"] * row["cumulative_dr"]))
  exit_date = path_dates[exit_offset - 1]
  net_return = exit_price * (1 - _EXIT_COST) / (entry_price * (1 + _ENTRY_COST)) - 1
  benchmark_return = float(
    benchmark.loc[exit_date, "close"] / benchmark.loc[entry_date, "open"] - 1
  )
  mfe, mae, drawdown = _path_metrics(
    rows, entry_price, exit_offset, exit_price, exit_reason == "fixed_d20"
  )
  return ExitResult(
    variant.key,
    signal.stock_code,
    signal.signal_date,
    str(getattr(signal, "signal_status", "UNKNOWN")),
    str(getattr(signal, "risk_level", "UNKNOWN")),
    str(getattr(signal, "market_regime", "UNKNOWN")),
    entry_date,
    exit_date,
    exit_offset,
    exit_reason,
    net_return,
    benchmark_return,
    net_return - benchmark_return,
    mfe,
    mae,
    drawdown,
  )


def run_dynamic_exit_backtest(
  signals: pd.DataFrame,
  prices: pd.DataFrame,
  benchmark: pd.DataFrame,
  calendar: list[date],
  variants: tuple[ExitVariant, ...] = VARIANTS,
) -> list[ExitResult]:
  results: list[ExitResult] = []
  for stock_code, stock_signals in signals.groupby("stock_code", sort=True):
    stock_prices = prices.loc[prices["stock_code"] == stock_code].set_index(
      "trade_date", drop=False
    )
    ordered = stock_signals.sort_values("signal_date").drop_duplicates("signal_date")
    cursor = 0
    while cursor < len(ordered):
      signal = ordered.iloc[cursor]
      position = _calendar_position(calendar, signal.signal_date)
      if position is None or position + 20 >= len(calendar):
        cursor += 1
        continue
      entry_date = calendar[position + 1]
      path_dates = calendar[position + 1:position + 21]
      rows = [_price_row(stock_prices, value) for value in path_dates]
      entry = rows[0]
      exit_row = rows[-1]
      if _holding_path_available(entry, entry_date, exit_row, rows):
        complete_rows = [row for row in rows if row is not None]
        results.extend(
          _variant_result(
            variant, signal, entry_date, path_dates, complete_rows, benchmark
          )
          for variant in variants
        )
        exit_date = calendar[position + 20]
        cursor = int((ordered["signal_date"] < exit_date).sum())
      else:
        cursor += 1
  return results


def _window(signal_date: date) -> str | None:
  for key, start, end in _FOLDS:
    if start <= signal_date <= end:
      return key
  return None


def _summary_row(variant_key: str, window: str, frame: pd.DataFrame) -> dict[str, object]:
  tail_count = max(1, math.ceil(len(frame) * 0.10))
  return {
    "variant_key": variant_key,
    "window": window,
    "sample_count": len(frame),
    "mean_net_return": float(frame["net_return"].mean()),
    "median_net_return": float(frame["net_return"].median()),
    "win_rate": float((frame["net_return"] > 0).mean()),
    "mean_excess_return": float(frame["excess_return"].mean()),
    "mean_holding_days": float(frame["holding_days"].mean()),
    "mean_max_drawdown": float(frame["max_drawdown"].mean()),
    "worst_max_drawdown": float(frame["max_drawdown"].min()),
    "worst_decile_mean": float(
      frame.nsmallest(tail_count, "net_return")["net_return"].mean()
    ),
    "dynamic_exit_rate": float((frame["exit_reason"] != "fixed_d20").mean()),
  }


def summarize_results(results: list[ExitResult]) -> list[dict[str, object]]:
  if not results:
    return []
  frame = pd.DataFrame([asdict(result) for result in results])
  frame["window"] = frame["signal_date"].map(_window)
  summary: list[dict[str, object]] = []
  for variant_key, variant_frame in frame.groupby("variant_key", sort=True):
    summary.append(_summary_row(variant_key, "ALL", variant_frame))
    for window, fold_frame in variant_frame.dropna(subset=["window"]).groupby("window"):
      summary.append(_summary_row(variant_key, str(window), fold_frame))
  return summary


def _score(deltas: dict[str, float]) -> float:
  return (
    deltas["mean_net_return"]
    + 0.50 * deltas["worst_decile_mean"]
    + 0.25 * deltas["mean_max_drawdown"]
    + 0.02 * deltas["win_rate"]
  )


def compare_to_baseline(summary: list[dict[str, object]]) -> list[dict[str, object]]:
  indexed = {
    (str(row["variant_key"]), str(row["window"])): row for row in summary
  }
  fields = (
    "mean_net_return",
    "median_net_return",
    "win_rate",
    "mean_excess_return",
    "mean_holding_days",
    "mean_max_drawdown",
    "worst_decile_mean",
  )
  comparisons: list[dict[str, object]] = []
  variant_keys = sorted({key for key, _ in indexed if key != BASELINE.key})
  for variant_key in variant_keys:
    fold_deltas: dict[str, dict[str, float]] = {}
    for fold, _, _ in _FOLDS:
      current = indexed[(variant_key, fold)]
      baseline = indexed[(BASELINE.key, fold)]
      fold_deltas[fold] = {
        field: float(current[field]) - float(baseline[field]) for field in fields
      }
    development = {
      field: sum(fold_deltas[fold][field] for fold in _DEVELOPMENT_FOLDS)
      / len(_DEVELOPMENT_FOLDS)
      for field in fields
    }
    validation = {
      field: sum(fold_deltas[fold][field] for fold in _VALIDATION_FOLDS)
      / len(_VALIDATION_FOLDS)
      for field in fields
    }
    comparisons.append({
      "variant_key": variant_key,
      "development_score": _score(development),
      "development_delta": development,
      "validation_delta": validation,
      "validation_passed": (
        validation["mean_net_return"] >= -0.001
        and validation["worst_decile_mean"] > 0
        and validation["mean_max_drawdown"] > 0
      ),
      "fold_deltas": fold_deltas,
    })
  return sorted(comparisons, key=lambda row: float(row["development_score"]), reverse=True)


def select_recommendation(
  comparisons: list[dict[str, object]],
) -> dict[str, object] | None:
  if not comparisons:
    return None
  winner = comparisons[0]
  return winner if bool(winner["validation_passed"]) else None


def _latest_source_run(connection: Connection[Any]) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT research_run_id FROM model.stock_selection_research_run
      WHERE study_key='trend_strength_counterfactual_features' AND status='completed'
      ORDER BY completed_at DESC NULLS LAST,started_at DESC LIMIT 1"""
    )
    row = cursor.fetchone()
  if row is None:
    raise RuntimeError("未找到已完成的选股历史特征研究运行")
  return row[0]


def run_database_backtest(
  connection: Connection[Any], source_run_id: UUID
) -> dict[str, object]:
  signals = _load_signals(connection, source_run_id, None, 40)
  benchmark = _load_index(connection)
  benchmark.index = pd.to_datetime(benchmark.index).date
  calendar = list(benchmark.index)
  codes = signals["stock_code"].drop_duplicates().tolist()
  prices = _load_prices(connection, codes)
  prices["trade_date"] = pd.to_datetime(prices["trade_date"]).dt.date
  results = run_dynamic_exit_backtest(
    signals, prices, benchmark, calendar, VARIANTS
  )
  summary = summarize_results(results)
  comparisons = compare_to_baseline(summary)
  recommendation = select_recommendation(comparisons)
  indexed = {
    (str(row["variant_key"]), str(row["window"])): row for row in summary
  }
  selected_key = str(
    (recommendation or (comparisons[0] if comparisons else {})).get(
      "variant_key", BASELINE.key
    )
  )
  return {
    "source_run_id": str(source_run_id),
    "signal_count": len(signals),
    "stock_count": len(codes),
    "cycle_count": len(results) // len(VARIANTS),
    "variant_count": len(VARIANTS),
    "costs": {"entry": _ENTRY_COST, "exit": _EXIT_COST},
    "development_folds": sorted(_DEVELOPMENT_FOLDS),
    "validation_folds": sorted(_VALIDATION_FOLDS),
    "baseline": indexed.get((BASELINE.key, "ALL")),
    "development_winner": comparisons[0] if comparisons else None,
    "recommendation": recommendation,
    "top_candidates": comparisons[:10],
    "selected_fold_summary": [
      indexed[(key, fold)]
      for fold, _, _ in _FOLDS
      for key in (BASELINE.key, selected_key)
    ],
    "limitations": [
      "日线无法还原盘中触发顺序；同日同时触发时按止损先成交。",
      "止损跳空按开盘价成交，未模拟跌停排队和盘口流动性。",
      "提前离场后的空闲资金未在事件回测中再投资。",
    ],
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID)
  args = parser.parse_args()
  connection = _connect()
  try:
    source_run_id = args.source_run_id or _latest_source_run(connection)
    print(json.dumps(
      run_database_backtest(connection, source_run_id),
      ensure_ascii=False,
      indent=2,
    ))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
