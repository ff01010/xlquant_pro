"""Deterministic rules for the triple-volume holding setup."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
from enum import StrEnum


TRIPLE_VOLUME_MA_WINDOWS: tuple[int, int, int] = (5, 10, 20)
TRIPLE_VOLUME_REFERENCE_DAYS = 5
CONSOLIDATION_WINDOW = 20
CONSOLIDATION_RANGE_RATIO_THRESHOLD = 0.12
CONSOLIDATION_SLOPE_ABS_THRESHOLD = 0.0015
CONSOLIDATION_ATR_PERIOD = 14
CONSOLIDATION_ATR_RATIO_THRESHOLD = 0.03
CONSOLIDATION_VOLUME_SHORT_WINDOW = 5
TRIPLE_VOLUME_REQUIRED_HISTORY = max(
  max(TRIPLE_VOLUME_MA_WINDOWS),
  TRIPLE_VOLUME_REFERENCE_DAYS + 1,
  CONSOLIDATION_WINDOW + 1,
)
_MAIN_BOARD_LIMIT_RATIO = Decimal("1.10")
_PRICE_QUANTUM = Decimal("0.01")


class TripleVolumePhase(StrEnum):
  SIGNAL = "SIGNAL"
  OBSERVING = "OBSERVING"
  ENTRY_T2 = "ENTRY_T2"
  ENTRY_T3 = "ENTRY_T3"
  CONSOLIDATING = "CONSOLIDATING"
  RIGHT_SIDE = "RIGHT_SIDE"


@dataclass(frozen=True)
class TripleVolumeBar:
  trade_date: date
  open: float
  high: float
  low: float
  close: float
  pre_close: float
  volume: float
  adjustment_factor: float = 1.0
  suspended: bool = False
  is_st: bool = False
  tradeable: bool = True

  def adjusted(self, price: float) -> float:
    return price * self.adjustment_factor


@dataclass(frozen=True)
class TripleVolumeCandidate:
  stock_code: str
  stock_name: str
  industry: str | None
  signal_date: date
  previous_trade_date: date
  as_of_date: date
  trading_day_age: int
  volume_ratio: float
  five_day_average_volume_ratio: float
  consolidation_range_ratio: float
  consolidation_slope_per_day: float
  consolidation_atr_ratio: float
  consolidation_volume_ratio_5_to_20: float
  signal_open: float
  signal_high: float
  signal_low: float
  signal_close: float
  signal_limit_up: bool
  latest_close: float
  support_distance: float
  signal_return: float
  phase: TripleVolumePhase
  base_position_ratio: float
  reserve_position_ratio: float


@dataclass(frozen=True)
class ConsolidationMetrics:
  range_ratio: float
  slope_per_day: float
  atr_ratio: float
  volume_ratio_5_to_20: float


def is_supported_stock(stock_code: str) -> bool:
  code, _, exchange = stock_code.partition(".")
  return not (
    exchange == "BJ"
    or (exchange == "SZ" and code.startswith(("300", "301")))
    or (exchange == "SH" and code.startswith(("688", "689")))
  )


def is_triple_volume_signal(
  current: TripleVolumeBar,
  previous: TripleVolumeBar,
  signal_history: tuple[TripleVolumeBar, ...],
  volume_ratio: float = 3.0,
) -> bool:
  reference_volume = average_prior_volume(current, previous, signal_history)
  consolidation = calculate_consolidation_metrics(current, signal_history)
  return (
    current.tradeable
    and not current.suspended
    and not current.is_st
    and current.open > 0
    and current.high >= current.low > 0
    and current.close > current.pre_close > 0
    and previous.volume > 0
    and reference_volume is not None
    and current.volume >= previous.volume * volume_ratio
    and current.volume >= reference_volume * volume_ratio
    and is_close_above_moving_averages(current, signal_history)
    and is_consolidation_setup(consolidation)
  )


def is_consolidation_setup(metrics: ConsolidationMetrics | None) -> bool:
  return (
    metrics is not None
    and metrics.range_ratio < CONSOLIDATION_RANGE_RATIO_THRESHOLD
    and abs(metrics.slope_per_day) < CONSOLIDATION_SLOPE_ABS_THRESHOLD
    and metrics.atr_ratio < CONSOLIDATION_ATR_RATIO_THRESHOLD
    and metrics.volume_ratio_5_to_20 < 1.0
  )


def calculate_consolidation_metrics(
  current: TripleVolumeBar,
  signal_history: tuple[TripleVolumeBar, ...],
) -> ConsolidationMetrics | None:
  if (
    len(signal_history) < CONSOLIDATION_WINDOW + 1
    or signal_history[-1].trade_date != current.trade_date
  ):
    return None
  bars = signal_history[-(CONSOLIDATION_WINDOW + 1):-1]
  if any(
    bar.high < bar.low
    or bar.low <= 0
    or bar.close <= 0
    or bar.pre_close <= 0
    or bar.adjustment_factor <= 0
    or bar.volume < 0
    for bar in bars
  ):
    return None

  adjusted_highs = tuple(bar.adjusted(bar.high) for bar in bars)
  adjusted_lows = tuple(bar.adjusted(bar.low) for bar in bars)
  adjusted_closes = tuple(bar.adjusted(bar.close) for bar in bars)
  mean_close = sum(adjusted_closes) / CONSOLIDATION_WINDOW
  if mean_close <= 0:
    return None

  range_ratio = (max(adjusted_highs) - min(adjusted_lows)) / mean_close
  x_mean = (CONSOLIDATION_WINDOW - 1) / 2
  slope_numerator = sum(
    (index - x_mean) * (close - mean_close)
    for index, close in enumerate(adjusted_closes)
  )
  slope_denominator = sum(
    (index - x_mean) ** 2
    for index in range(CONSOLIDATION_WINDOW)
  )
  slope_per_day = slope_numerator / slope_denominator / mean_close

  atr_bars = bars[-CONSOLIDATION_ATR_PERIOD:]
  true_ranges = tuple(
    max(
      bar.adjusted(bar.high) - bar.adjusted(bar.low),
      abs(bar.adjusted(bar.high) - bar.adjusted(bar.pre_close)),
      abs(bar.adjusted(bar.low) - bar.adjusted(bar.pre_close)),
    )
    for bar in atr_bars
  )
  atr_ratio = (
    sum(true_ranges)
    / CONSOLIDATION_ATR_PERIOD
    / adjusted_closes[-1]
  )

  average_volume_20 = sum(bar.volume for bar in bars) / CONSOLIDATION_WINDOW
  if average_volume_20 <= 0:
    return None
  average_volume_5 = (
    sum(bar.volume for bar in bars[-CONSOLIDATION_VOLUME_SHORT_WINDOW:])
    / CONSOLIDATION_VOLUME_SHORT_WINDOW
  )
  return ConsolidationMetrics(
    range_ratio=range_ratio,
    slope_per_day=slope_per_day,
    atr_ratio=atr_ratio,
    volume_ratio_5_to_20=average_volume_5 / average_volume_20,
  )


def average_prior_volume(
  current: TripleVolumeBar,
  previous: TripleVolumeBar,
  signal_history: tuple[TripleVolumeBar, ...],
) -> float | None:
  required_history = TRIPLE_VOLUME_REFERENCE_DAYS + 1
  if (
    len(signal_history) < required_history
    or signal_history[-1].trade_date != current.trade_date
    or signal_history[-2].trade_date != previous.trade_date
  ):
    return None
  reference_bars = signal_history[-required_history:-1]
  if any(bar.volume < 0 for bar in reference_bars):
    return None
  average_volume = sum(bar.volume for bar in reference_bars) / TRIPLE_VOLUME_REFERENCE_DAYS
  return average_volume if average_volume > 0 else None


def is_close_above_moving_averages(
  current: TripleVolumeBar,
  signal_history: tuple[TripleVolumeBar, ...],
) -> bool:
  maximum_window = max(TRIPLE_VOLUME_MA_WINDOWS)
  if (
    len(signal_history) < maximum_window
    or signal_history[-1].trade_date != current.trade_date
  ):
    return False
  moving_average_history = signal_history[-maximum_window:]
  if any(
    bar.close <= 0 or bar.adjustment_factor <= 0
    for bar in moving_average_history
  ):
    return False
  adjusted_closes = tuple(
    bar.adjusted(bar.close)
    for bar in moving_average_history
  )
  adjusted_current_close = current.adjusted(current.close)
  return all(
    adjusted_current_close > sum(adjusted_closes[-window:]) / window
    for window in TRIPLE_VOLUME_MA_WINDOWS
  )


def is_t1_bearish_expansion(
  signal: TripleVolumeBar,
  t1: TripleVolumeBar,
) -> bool:
  return (
    not t1.suspended
    and t1.close < t1.open
    and t1.volume > signal.volume
  )


def is_main_board_limit_up(bar: TripleVolumeBar) -> bool:
  if bar.pre_close <= 0 or bar.close <= 0:
    return False
  limit_up_price = (
    Decimal(str(bar.pre_close)) * _MAIN_BOARD_LIMIT_RATIO
  ).quantize(_PRICE_QUANTUM, rounding=ROUND_HALF_UP)
  return Decimal(str(bar.close)) == limit_up_price


def build_candidate(
  stock_code: str,
  stock_name: str,
  industry: str | None,
  previous: TripleVolumeBar,
  path: tuple[TripleVolumeBar, ...],
  signal_history: tuple[TripleVolumeBar, ...],
) -> TripleVolumeCandidate | None:
  if (
    not is_supported_stock(stock_code)
    or not path
    or not is_triple_volume_signal(path[0], previous, signal_history)
  ):
    return None
  signal = path[0]
  latest = path[-1]
  if len(path) > 1 and is_t1_bearish_expansion(signal, path[1]):
    return None
  if latest.suspended or latest.is_st or not latest.tradeable:
    return None
  tradable_path = tuple(bar for bar in path[1:] if not bar.suspended and bar.low > 0)
  signal_support = signal.adjusted(signal.low)
  if any(bar.adjusted(bar.low) < signal_support for bar in tradable_path):
    return None
  age = len(path) - 1
  phase = _phase(path, age)
  base_position = 0.0 if age < 2 else 0.25 if age == 2 else 0.5
  reference_volume = average_prior_volume(signal, previous, signal_history)
  consolidation = calculate_consolidation_metrics(signal, signal_history)
  if reference_volume is None or consolidation is None:
    return None
  return TripleVolumeCandidate(
    stock_code=stock_code,
    stock_name=stock_name,
    industry=industry,
    signal_date=signal.trade_date,
    previous_trade_date=previous.trade_date,
    as_of_date=latest.trade_date,
    trading_day_age=age,
    volume_ratio=signal.volume / previous.volume,
    five_day_average_volume_ratio=signal.volume / reference_volume,
    consolidation_range_ratio=consolidation.range_ratio,
    consolidation_slope_per_day=consolidation.slope_per_day,
    consolidation_atr_ratio=consolidation.atr_ratio,
    consolidation_volume_ratio_5_to_20=consolidation.volume_ratio_5_to_20,
    signal_open=signal.open,
    signal_high=signal.high,
    signal_low=signal.low,
    signal_close=signal.close,
    signal_limit_up=is_main_board_limit_up(signal),
    latest_close=latest.close,
    support_distance=latest.adjusted(latest.close) / signal_support - 1,
    signal_return=latest.adjusted(latest.close) / signal.adjusted(signal.close) - 1,
    phase=phase,
    base_position_ratio=base_position,
    reserve_position_ratio=1 - base_position,
  )


def _phase(
  path: tuple[TripleVolumeBar, ...],
  age: int,
) -> TripleVolumePhase:
  if age == 0:
    return TripleVolumePhase.SIGNAL
  if age == 1:
    return TripleVolumePhase.OBSERVING
  if age == 2:
    return TripleVolumePhase.ENTRY_T2
  if age == 3:
    return TripleVolumePhase.ENTRY_T3
  latest = path[-1]
  previous = path[-2]
  prior_high = max(bar.adjusted(bar.high) for bar in path[:-1])
  if latest.adjusted(latest.close) > prior_high and latest.volume > previous.volume:
    return TripleVolumePhase.RIGHT_SIDE
  return TripleVolumePhase.CONSOLIDATING
