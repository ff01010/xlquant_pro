"""Settlement rules for post-signal observational event studies."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Iterable


HORIZONS = (3, 5, 10, 20)
D1_STOP_LOSS = 0.02
D1_STOP_POLICY_VERSION = "d1_stop_2pct_v1"


@dataclass(frozen=True)
class OutcomeBar:
  trade_date: date
  open: float | None
  high: float | None
  low: float | None
  close: float | None
  is_suspended: bool = False


@dataclass(frozen=True)
class EventOutcome:
  horizon_days: int
  status: str
  entry_date: date | None = None
  exit_date: date | None = None
  entry_price: float | None = None
  exit_price: float | None = None
  stock_return: float | None = None
  benchmark_return: float | None = None
  excess_return: float | None = None
  mfe: float | None = None
  mae: float | None = None
  max_holding_drawdown: float | None = None
  exit_reason: str | None = None
  unavailable_reason: str | None = None


@dataclass(frozen=True)
class D1StopDecision:
  status: str
  exit_date: date | None = None
  exit_price: float | None = None
  exit_reason: str | None = None


@dataclass(frozen=True)
class PositionValuation:
  valuation_date: date
  status: str
  holding_days: int | None = None
  close_price: float | None = None
  gross_return: float | None = None
  benchmark_return: float | None = None
  mfe: float | None = None
  mae: float | None = None
  max_holding_drawdown: float | None = None
  unavailable_reason: str | None = None


def current_position_valuation(
  stock_bars: Iterable[OutcomeBar],
  benchmark_bars: Iterable[OutcomeBar],
  valuation_date: date,
  entry_price: float | None = None,
  entry_price_basis: str = "next_open",
) -> PositionValuation:
  stock_by_date = {bar.trade_date: bar for bar in stock_bars if _complete(bar)}
  benchmark = tuple(bar for bar in benchmark_bars if _complete(bar))
  if not benchmark or benchmark[-1].trade_date != valuation_date:
    return _unavailable_valuation(valuation_date, "benchmark_close_not_available")
  entry_day = benchmark[0]
  same_close = entry_price_basis == "same_close"
  effective_entry_price = (
    float(entry_price) if _positive(entry_price)
    else _entry_open(stock_by_date.get(entry_day.trade_date))
  )
  current = stock_by_date.get(valuation_date)
  if effective_entry_price is None:
    return _unavailable_valuation(valuation_date, "entry_price_not_available")
  if current is None or not _positive(current.close):
    return _unavailable_valuation(valuation_date, "stock_close_not_available")
  path = tuple(
    bar for day, bar in sorted(stock_by_date.items())
    if (entry_day.trade_date < day if same_close else entry_day.trade_date <= day)
    and day <= valuation_date
  )
  benchmark_entry_price = entry_day.close if same_close else entry_day.open
  if not path or not _positive(benchmark_entry_price):
    return _unavailable_valuation(valuation_date, "holding_period_not_started")
  close_price = float(current.close or 0)
  benchmark_return = (
    float(benchmark[-1].close or 0) / float(benchmark_entry_price or 0) - 1
  )
  return PositionValuation(
    valuation_date=valuation_date,
    status="available",
    holding_days=len(benchmark) - int(same_close),
    close_price=close_price,
    gross_return=close_price / effective_entry_price - 1,
    benchmark_return=benchmark_return,
    mfe=max(float(bar.high or 0) / effective_entry_price - 1 for bar in path),
    mae=min(float(bar.low or 0) / effective_entry_price - 1 for bar in path),
    max_holding_drawdown=_max_holding_drawdown(effective_entry_price, path),
  )


def settle_outcomes(
  stock_bars: Iterable[OutcomeBar],
  benchmark_bars: Iterable[OutcomeBar],
  entry_price: float | None = None,
  entry_price_basis: str = "next_open",
  d1_stop_loss: float | None = None,
) -> tuple[EventOutcome, ...]:
  """Settle fixed horizons from an explicit open or same-close entry basis."""
  stock = tuple(stock_bars)
  stock_by_date = {bar.trade_date: bar for bar in stock if _complete(bar)}
  benchmark = tuple(bar for bar in benchmark_bars if _complete(bar))
  if not benchmark:
    return tuple(_pending(horizon) for horizon in HORIZONS)
  entry_day = benchmark[0].trade_date
  entry = stock_by_date.get(entry_day)
  same_close = entry_price_basis == "same_close"
  effective_entry_price = (
    float(entry_price) if same_close and _positive(entry_price)
    else _entry_open(entry)
  )
  if entry is None or entry.is_suspended or effective_entry_price is None:
    return tuple(_skipped(horizon, "next_day_not_tradable") for horizon in HORIZONS)
  if same_close and d1_stop_loss is not None:
    stop = evaluate_d1_stop(stock, benchmark, effective_entry_price, d1_stop_loss)
    if stop.status == "stopped":
      return tuple(
        _settle_d1_stop(
          horizon,
          entry,
          effective_entry_price,
          benchmark,
          stop,
        )
        for horizon in HORIZONS
      )
  return tuple(
    _settle_horizon(
      horizon,
      entry,
      effective_entry_price,
      stock_by_date,
      benchmark,
      same_close,
    )
    for horizon in HORIZONS
  )


def evaluate_d1_stop(
  stock_bars: Iterable[OutcomeBar],
  benchmark_bars: Iterable[OutcomeBar],
  entry_price: float,
  stop_loss: float = D1_STOP_LOSS,
) -> D1StopDecision:
  """Evaluate the first post-entry session once, without deferring to D2."""
  benchmark = tuple(bar for bar in benchmark_bars if _complete(bar))
  if len(benchmark) < 2:
    return D1StopDecision(status="pending")
  d1_date = benchmark[1].trade_date
  stock_by_date = {bar.trade_date: bar for bar in stock_bars}
  d1 = stock_by_date.get(d1_date)
  if d1 is None or d1.is_suspended or not _complete(d1):
    return D1StopDecision(status="clear")
  stop_price = entry_price * (1 - stop_loss)
  if float(d1.open or 0) <= stop_price:
    return D1StopDecision(
      status="stopped",
      exit_date=d1_date,
      exit_price=float(d1.open or 0),
      exit_reason="d1_gap_stop",
    )
  if float(d1.low or 0) <= stop_price:
    return D1StopDecision(
      status="stopped",
      exit_date=d1_date,
      exit_price=stop_price,
      exit_reason="d1_touch_stop",
    )
  return D1StopDecision(status="clear")


def _settle_d1_stop(
  horizon: int,
  entry: OutcomeBar,
  entry_price: float,
  benchmark: tuple[OutcomeBar, ...],
  stop: D1StopDecision,
) -> EventOutcome:
  exit_price = float(stop.exit_price or 0)
  stock_return = exit_price / entry_price - 1
  benchmark_entry_price = benchmark[0].close
  benchmark_return = (
    float(benchmark[1].close or 0) / float(benchmark_entry_price or 0) - 1
  )
  return EventOutcome(
    horizon_days=horizon,
    status="completed",
    entry_date=entry.trade_date,
    exit_date=stop.exit_date,
    entry_price=entry_price,
    exit_price=exit_price,
    stock_return=stock_return,
    benchmark_return=benchmark_return,
    excess_return=stock_return - benchmark_return,
    mfe=max(0.0, stock_return),
    mae=min(0.0, stock_return),
    max_holding_drawdown=min(0.0, stock_return),
    exit_reason=stop.exit_reason,
  )


def _settle_horizon(
  horizon: int,
  entry: OutcomeBar,
  entry_price: float,
  stock_by_date: dict[date, OutcomeBar],
  benchmark: tuple[OutcomeBar, ...],
  same_close: bool,
) -> EventOutcome:
  exit_index = horizon if same_close else horizon - 1
  if len(benchmark) <= exit_index:
    return _pending(horizon, entry.trade_date, entry_price)
  exit_benchmark = benchmark[exit_index]
  exit_stock = stock_by_date.get(exit_benchmark.trade_date)
  if exit_stock is None or exit_stock.is_suspended or not _positive(exit_stock.close):
    return _skipped(
      horizon,
      "horizon_exit_not_tradable",
      entry.trade_date,
      exit_benchmark.trade_date,
      entry_price,
    )
  path = tuple(
    bar for day, bar in stock_by_date.items()
    if (entry.trade_date < day if same_close else entry.trade_date <= day)
    and day <= exit_benchmark.trade_date
    and not bar.is_suspended
  )
  exit_price = float(exit_stock.close or 0)
  stock_return = exit_price / entry_price - 1
  benchmark_entry_price = benchmark[0].close if same_close else benchmark[0].open
  if not _positive(benchmark_entry_price):
    return _skipped(
      horizon,
      "benchmark_entry_price_not_available",
      entry.trade_date,
      exit_benchmark.trade_date,
      entry_price,
    )
  benchmark_return = (
    float(exit_benchmark.close or 0) / float(benchmark_entry_price or 0) - 1
  )
  return EventOutcome(
    horizon_days=horizon,
    status="completed",
    entry_date=entry.trade_date,
    exit_date=exit_benchmark.trade_date,
    entry_price=entry_price,
    exit_price=exit_price,
    stock_return=stock_return,
    benchmark_return=benchmark_return,
    excess_return=stock_return - benchmark_return,
    mfe=max(float(bar.high or 0) / entry_price - 1 for bar in path),
    mae=min(float(bar.low or 0) / entry_price - 1 for bar in path),
    max_holding_drawdown=_max_holding_drawdown(entry_price, path),
    exit_reason="fixed_horizon",
  )


def _max_holding_drawdown(entry_price: float, path: tuple[OutcomeBar, ...]) -> float:
  peak = entry_price
  drawdown = 0.0
  for bar in path:
    close = float(bar.close or 0)
    peak = max(peak, close)
    drawdown = min(drawdown, close / peak - 1)
  return drawdown


def _complete(bar: OutcomeBar) -> bool:
  return all(_positive(value) for value in (bar.open, bar.high, bar.low, bar.close))


def _positive(value: float | None) -> bool:
  return value is not None and float(value) > 0


def _entry_open(bar: OutcomeBar | None) -> float | None:
  return None if bar is None or not _positive(bar.open) else float(bar.open or 0)


def _unavailable_valuation(valuation_date: date, reason: str) -> PositionValuation:
  return PositionValuation(
    valuation_date=valuation_date,
    status="unavailable",
    unavailable_reason=reason,
  )


def _pending(
  horizon: int,
  entry_date: date | None = None,
  entry_price: float | None = None,
) -> EventOutcome:
  return EventOutcome(
    horizon_days=horizon,
    status="pending",
    entry_date=entry_date,
    entry_price=entry_price,
    unavailable_reason="future_horizon_not_available",
  )


def _skipped(
  horizon: int,
  reason: str,
  entry_date: date | None = None,
  exit_date: date | None = None,
  entry_price: float | None = None,
) -> EventOutcome:
  return EventOutcome(
    horizon_days=horizon,
    status="skipped",
    entry_date=entry_date,
    exit_date=exit_date,
    entry_price=entry_price,
    unavailable_reason=reason,
  )
