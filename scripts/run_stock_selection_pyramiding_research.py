"""Compare fixed-weight and signal-driven pyramiding position policies."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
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
from scripts.run_stock_selection_signal_research import _connect

_ENTRY_COST = 0.0008
_EXIT_COST = 0.0013
_PRICE_TICK = Decimal("0.01")
_RISK_WARNING_LIMIT_CHANGE = date(2026, 7, 6)


@dataclass(frozen=True)
class PyramidingVariant:
  key: str
  initial_weight: float
  add_weights: tuple[float, ...]
  confirmation_only: bool = False


@dataclass(frozen=True)
class PositionResult:
  variant_key: str
  stock_code: str
  signal_date: date
  entry_date: date
  exit_date: date
  add_count: int
  add_entry_dates: tuple[date, ...]
  deployed_weight: float
  net_return: float
  benchmark_return: float
  excess_return: float
  mfe: float
  mae: float
  max_drawdown: float
  capital_utilization: float


@dataclass(frozen=True)
class _Tranche:
  entry_date: date
  weight: float
  adjusted_entry_price: float


BASELINE = PyramidingVariant("baseline_full", 1.0, ())
ONE_ADD = PyramidingVariant("one_add_50_50", 0.5, (0.5,))
TWO_ADDS = PyramidingVariant("two_adds_50_25_25", 0.5, (0.25, 0.25))
CONFIRMATION_ADDS = PyramidingVariant(
  "confirmation_adds_50_25_25",
  0.5,
  (0.25, 0.25),
  confirmation_only=True,
)
VARIANTS = (BASELINE, ONE_ADD, TWO_ADDS, CONFIRMATION_ADDS)
_FOLDS = (
  ("WF1", date(2023, 8, 1), date(2024, 1, 31)),
  ("WF2", date(2024, 2, 1), date(2024, 7, 31)),
  ("WF3", date(2024, 8, 1), date(2025, 1, 31)),
  ("WF4", date(2025, 2, 1), date(2025, 7, 31)),
  ("WF5", date(2025, 8, 1), date(2026, 1, 31)),
)


def _calendar_position(calendar: list[date], value: date) -> int | None:
  try:
    return calendar.index(value)
  except ValueError:
    return None


def _price_row(prices: pd.DataFrame, trade_date: date) -> pd.Series | None:
  if prices.index.name == "trade_date":
    if trade_date not in prices.index:
      return None
    row = prices.loc[trade_date]
    return row.iloc[-1] if isinstance(row, pd.DataFrame) else row
  matches = prices.loc[prices["trade_date"] == trade_date]
  return None if matches.empty else matches.iloc[-1]


def _entry_is_tradeable(entry: pd.Series | None, entry_date: date) -> bool:
  if entry is None or bool(entry["is_suspended"]) or float(entry["open"] or 0) <= 0:
    return False
  pre_close = Decimal(str(entry["pre_close"] or 0))
  if pre_close <= 0:
    return True
  board = entry["board"]
  if board == "北交所":
    rate = Decimal("0.30")
  elif board in {"创业板", "科创板"}:
    rate = Decimal("0.20")
  elif bool(entry["is_st"]) and entry_date < _RISK_WARNING_LIMIT_CHANGE:
    rate = Decimal("0.05")
  else:
    rate = Decimal("0.10")
  upper_limit = (pre_close * (Decimal("1") + rate)).quantize(
    _PRICE_TICK, rounding=ROUND_HALF_UP
  )
  return Decimal(str(entry["open"])) < upper_limit


def _terminal_contribution(
  weight: float,
  entry: pd.Series,
  exit_row: pd.Series,
) -> float:
  entry_adjusted = float(entry["open"] * entry["cumulative_dr"])
  exit_adjusted = float(exit_row["close"] * exit_row["cumulative_dr"])
  contribution = weight * exit_adjusted * (1 - _EXIT_COST)
  return contribution / (entry_adjusted * (1 + _ENTRY_COST))


def _path_metrics(
  prices: pd.DataFrame,
  path_dates: list[date],
  tranches: list[_Tranche],
) -> tuple[float, float, float, float]:
  close_values = [1.0]
  high_values: list[float] = []
  low_values: list[float] = []
  deployed_weights: list[float] = []
  for trade_date in path_dates:
    row = _price_row(prices, trade_date)
    assert row is not None
    active = [tranche for tranche in tranches if tranche.entry_date <= trade_date]
    deployed = sum(tranche.weight for tranche in active)
    cash = 1 - deployed

    def marked_value(field: str) -> float:
      adjusted_price = float(row[field] * row["cumulative_dr"])
      return cash + sum(
        tranche.weight * adjusted_price
        / (tranche.adjusted_entry_price * (1 + _ENTRY_COST))
        for tranche in active
      )

    close_values.append(marked_value("close"))
    high_values.append(marked_value("high"))
    low_values.append(marked_value("low"))
    deployed_weights.append(deployed)
  running_peak = close_values[0]
  drawdowns: list[float] = []
  for value in close_values:
    running_peak = max(running_peak, value)
    drawdowns.append(value / running_peak - 1)
  return (
    max(high_values) - 1,
    min(low_values) - 1,
    min(drawdowns),
    sum(deployed_weights) / len(deployed_weights),
  )


def _first_retest_date(
  signal: object,
  prices: pd.DataFrame,
  calendar: list[date],
) -> date | None:
  if pd.isna(signal.breakout_level):
    return None
  signal_position = _calendar_position(calendar, signal.signal_date)
  if signal_position is None:
    return None
  level = float(signal.breakout_level)
  for offset in range(1, 6):
    if signal_position + offset >= len(calendar):
      return None
    observed = _price_row(prices, calendar[signal_position + offset])
    if observed is None:
      continue
    if float(observed["low"]) <= level * 1.02 and float(observed["close"]) >= level * 0.99:
      return calendar[signal_position + offset]
  return None


def _add_signal_dates(
  variant: PyramidingVariant,
  initial_signal: object,
  cycle_signals: pd.DataFrame,
  prices: pd.DataFrame,
  calendar: list[date],
  exit_date: date,
) -> list[date]:
  if not variant.confirmation_only:
    dates = cycle_signals.loc[
      cycle_signals["signal_date"] > initial_signal.signal_date,
      "signal_date",
    ]
    return sorted(set(dates.tolist()))
  events: set[date] = set()
  breakouts = cycle_signals.loc[cycle_signals["signal_status"] == "BREAKOUT"]
  for breakout in breakouts.itertuples():
    if initial_signal.signal_date < breakout.signal_date < exit_date:
      events.add(breakout.signal_date)
    retest_date = _first_retest_date(breakout, prices, calendar)
    if retest_date is not None and initial_signal.signal_date < retest_date < exit_date:
      events.add(retest_date)
  return sorted(events)


def _holding_path_available(
  entry: pd.Series | None,
  entry_date: date,
  exit_row: pd.Series | None,
  path_rows: list[pd.Series | None],
) -> bool:
  return (
    _entry_is_tradeable(entry, entry_date)
    and exit_row is not None
    and all(row is not None and not bool(row["is_suspended"]) for row in path_rows)
    and float(exit_row["close"] or 0) > 0
  )


def _execute_adds(
  variant: PyramidingVariant,
  add_dates: list[date],
  prices: pd.DataFrame,
  calendar: list[date],
  exit_row: pd.Series,
) -> tuple[float, list[_Tranche]]:
  terminal_value = 0.0
  tranches: list[_Tranche] = []
  for add_signal_date in add_dates:
    if len(tranches) >= len(variant.add_weights):
      break
    add_position = _calendar_position(calendar, add_signal_date)
    if add_position is None or add_position + 1 >= len(calendar):
      continue
    entry_date = calendar[add_position + 1]
    entry = _price_row(prices, entry_date)
    if not _entry_is_tradeable(entry, entry_date):
      continue
    assert entry is not None
    weight = variant.add_weights[len(tranches)]
    terminal_value += _terminal_contribution(weight, entry, exit_row)
    tranches.append(_Tranche(
      entry_date,
      weight,
      float(entry["open"] * entry["cumulative_dr"]),
    ))
  return terminal_value, tranches


def _cycle_result(
  variant: PyramidingVariant,
  signal: object,
  cycle_signals: pd.DataFrame,
  prices: pd.DataFrame,
  benchmark: pd.DataFrame,
  calendar: list[date],
) -> PositionResult | None:
  signal_position = _calendar_position(calendar, signal.signal_date)
  if signal_position is None or signal_position + 20 >= len(calendar):
    return None
  entry_date = calendar[signal_position + 1]
  exit_date = calendar[signal_position + 20]
  entry = _price_row(prices, entry_date)
  exit_row = _price_row(prices, exit_date)
  path_dates = calendar[signal_position + 1:signal_position + 21]
  path_rows = [_price_row(prices, trade_date) for trade_date in path_dates]
  if not _holding_path_available(entry, entry_date, exit_row, path_rows):
    return None
  assert entry is not None and exit_row is not None
  terminal_value = _terminal_contribution(variant.initial_weight, entry, exit_row)
  initial_tranche = _Tranche(
    entry_date,
    variant.initial_weight,
    float(entry["open"] * entry["cumulative_dr"]),
  )
  add_dates = _add_signal_dates(
    variant, signal, cycle_signals, prices, calendar, exit_date
  )
  add_value, add_tranches = _execute_adds(
    variant, add_dates, prices, calendar, exit_row
  )
  terminal_value += add_value
  tranches = [initial_tranche, *add_tranches]
  add_count = len(add_tranches)
  deployed_weight = variant.initial_weight + sum(variant.add_weights[:add_count])
  net_return = 1 - deployed_weight + terminal_value - 1
  benchmark_return = float(
    benchmark.loc[exit_date, "close"] / benchmark.loc[entry_date, "open"] - 1
  )
  mfe, mae, max_drawdown, utilization = _path_metrics(
    prices, path_dates, tranches
  )
  return PositionResult(
    variant.key,
    signal.stock_code,
    signal.signal_date,
    entry_date,
    exit_date,
    add_count,
    tuple(tranche.entry_date for tranche in add_tranches),
    deployed_weight,
    net_return,
    benchmark_return,
    net_return - benchmark_return,
    mfe,
    mae,
    max_drawdown,
    utilization,
  )


def run_pyramiding_backtest(
  signals: pd.DataFrame,
  prices: pd.DataFrame,
  benchmark: pd.DataFrame,
  calendar: list[date],
  variants: tuple[PyramidingVariant, ...],
) -> list[PositionResult]:
  results: list[PositionResult] = []
  for stock_code, stock_signals in signals.groupby("stock_code", sort=True):
    stock_prices = prices.loc[prices["stock_code"] == stock_code].set_index(
      "trade_date", drop=False
    )
    for variant in variants:
      ordered_signals = stock_signals.sort_values("signal_date")
      cursor = 0
      while cursor < len(ordered_signals):
        signal = ordered_signals.iloc[cursor]
        signal_position = _calendar_position(calendar, signal.signal_date)
        if signal_position is None or signal_position + 20 >= len(calendar):
          cursor += 1
          continue
        exit_date = calendar[signal_position + 20]
        cycle_signals = ordered_signals.loc[
          (ordered_signals["signal_date"] >= signal.signal_date)
          & (ordered_signals["signal_date"] < exit_date)
        ]
        result = _cycle_result(
          variant, signal, cycle_signals, stock_prices, benchmark, calendar
        )
        if result is not None:
          results.append(result)
          cursor = int((ordered_signals["signal_date"] < exit_date).sum())
        else:
          cursor = int(
            (ordered_signals["signal_date"] <= signal.signal_date).sum()
          )
  return results


def _window(signal_date: date) -> str | None:
  for key, start, end in _FOLDS:
    if start <= signal_date <= end:
      return key
  return None


def _summary_row(
  variant_key: str,
  window: str,
  frame: pd.DataFrame,
) -> dict[str, object]:
  tail_count = max(1, math.ceil(len(frame) * 0.10))
  return {
    "variant_key": variant_key,
    "window": window,
    "sample_count": len(frame),
    "add_rate": float((frame["add_count"] > 0).mean()),
    "mean_add_count": float(frame["add_count"].mean()),
    "mean_net_return": float(frame["net_return"].mean()),
    "median_net_return": float(frame["net_return"].median()),
    "win_rate": float((frame["net_return"] > 0).mean()),
    "mean_excess_return": float(frame["excess_return"].mean()),
    "worst_max_drawdown": float(frame["max_drawdown"].min()),
    "mean_mfe": float(frame["mfe"].mean()),
    "mean_mae": float(frame["mae"].mean()),
    "worst_decile_mean": float(
      frame.nsmallest(tail_count, "net_return")["net_return"].mean()
    ),
    "mean_capital_utilization": float(frame["capital_utilization"].mean()),
  }


def summarize_results(results: list[PositionResult]) -> list[dict[str, object]]:
  if not results:
    return []
  frame = pd.DataFrame([result.__dict__ for result in results])
  frame["window"] = frame["signal_date"].map(_window)
  summaries: list[dict[str, object]] = []
  for variant_key, variant_frame in frame.groupby("variant_key", sort=True):
    fold_rows: list[dict[str, object]] = []
    for window, fold_frame in variant_frame.dropna(subset=["window"]).groupby("window"):
      fold_rows.append(_summary_row(variant_key, str(window), fold_frame))
    overall = _summary_row(variant_key, "ALL", variant_frame)
    overall["profitable_fold_count"] = sum(
      float(row["mean_net_return"]) > 0 for row in fold_rows
    )
    overall["positive_excess_fold_count"] = sum(
      float(row["mean_excess_return"]) > 0 for row in fold_rows
    )
    overall["fold_count"] = len(fold_rows)
    summaries.append(overall)
    summaries.extend(fold_rows)
  return summaries


def _latest_source_run(connection: Connection[Any]) -> UUID:
  with connection.cursor() as cursor:
    cursor.execute(
      """SELECT research_run_id FROM model.stock_selection_research_run
      WHERE study_key='trend_strength_counterfactual_features' AND status='completed'
      ORDER BY completed_at DESC NULLS LAST, created_at DESC LIMIT 1"""
    )
    row = cursor.fetchone()
  if row is None:
    raise RuntimeError("未找到已完成的选股历史特征研究运行")
  return row[0]


def _comparison(summary: list[dict[str, object]]) -> list[dict[str, object]]:
  overall = {
    str(row["variant_key"]): row
    for row in summary
    if row["window"] == "ALL"
  }
  baseline = overall[BASELINE.key]
  fields = (
    "mean_net_return",
    "median_net_return",
    "win_rate",
    "mean_excess_return",
    "worst_max_drawdown",
    "worst_decile_mean",
  )
  return [
    {
      "variant_key": key,
      **{
        f"delta_{field}": float(row[field]) - float(baseline[field])
        for field in fields
      },
    }
    for key, row in overall.items()
    if key != BASELINE.key
  ]


def run_database_backtest(
  connection: Connection[Any],
  source_run_id: UUID,
) -> dict[str, object]:
  signals = _load_signals(connection, source_run_id, None, 40)
  signals["signal_date"] = pd.to_datetime(signals["signal_date"]).dt.date
  benchmark = _load_index(connection)
  benchmark.index = pd.to_datetime(benchmark.index).date
  calendar = list(benchmark.index)
  codes = signals["stock_code"].drop_duplicates().tolist()
  prices = _load_prices(connection, codes)
  prices["trade_date"] = pd.to_datetime(prices["trade_date"]).dt.date
  results = run_pyramiding_backtest(
    signals, prices, benchmark, calendar, VARIANTS
  )
  summary = summarize_results(results)
  return {
    "source_run_id": str(source_run_id),
    "signal_count": len(signals),
    "stock_count": len(codes),
    "completed_position_count": len(results),
    "summary": summary,
    "comparison_to_baseline": _comparison(summary),
  }


def main() -> None:
  parser = argparse.ArgumentParser()
  parser.add_argument("--source-run-id", type=UUID)
  args = parser.parse_args()
  connection = _connect()
  try:
    source_run_id = args.source_run_id or _latest_source_run(connection)
    report = run_database_backtest(connection, source_run_id)
    print(json.dumps(report, ensure_ascii=False, indent=2))
  finally:
    connection.close()


if __name__ == "__main__":
  main()
