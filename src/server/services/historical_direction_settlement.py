"""Deterministic settlement for historical four-class labels."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

ADX_PERIOD = 14
ADX_TREND_THRESHOLD = 25.0


@dataclass(frozen=True)
class ActualSettlement:
  actual_open: Decimal
  actual_close: Decimal
  direction: str
  regime: str

  @property
  def label(self) -> str:
    return f"{self.regime}_{self.direction}"


def settle_actual_label(bars: list[dict[str, Any]], target_date: date) -> tuple[ActualSettlement | None, str | None]:
  """Use only daily bars up to the target date to calculate the actual state."""

  if not bars or bars[-1]["trade_date"] != target_date:
    return None, "缺失目标交易日日线行情"
  target_bar = bars[-1]
  required_fields = ("open", "high", "low", "close")
  if any(target_bar[field] is None for field in required_fields):
    return None, "目标交易日日线 OHLC 不完整"
  adx = calculate_adx(bars)
  if adx is None:
    return None, f"ADX{ADX_PERIOD} 计算所需日线不足或 OHLC 不完整"
  direction = "UP" if target_bar["close"] > target_bar["open"] else "DOWN"
  regime = "TREND" if adx >= ADX_TREND_THRESHOLD else "RANGE"
  return ActualSettlement(target_bar["open"], target_bar["close"], direction, regime), None


def calculate_adx(bars: list[dict[str, Any]], period: int = ADX_PERIOD) -> float | None:
  """Calculate Wilder ADX from ascending daily OHLC bars."""

  if len(bars) < period * 2:
    return None
  directional_bars: list[tuple[float, float, float]] = []
  for previous, current in zip(bars, bars[1:]):
    values = (previous["high"], previous["low"], previous["close"], current["high"], current["low"], current["close"])
    if any(value is None for value in values):
      return None
    previous_high, previous_low, previous_close, high, low, close = (float(value) for value in values)
    upward_move = high - previous_high
    downward_move = previous_low - low
    plus_dm = upward_move if upward_move > downward_move and upward_move > 0 else 0.0
    minus_dm = downward_move if downward_move > upward_move and downward_move > 0 else 0.0
    true_range = max(high - low, abs(high - previous_close), abs(low - previous_close))
    directional_bars.append((true_range, plus_dm, minus_dm))

  if len(directional_bars) < period * 2 - 1:
    return None
  smoothed_tr = sum(item[0] for item in directional_bars[:period])
  smoothed_plus = sum(item[1] for item in directional_bars[:period])
  smoothed_minus = sum(item[2] for item in directional_bars[:period])
  dx_values = [_calculate_dx(smoothed_tr, smoothed_plus, smoothed_minus)]
  for true_range, plus_dm, minus_dm in directional_bars[period:]:
    smoothed_tr = smoothed_tr - smoothed_tr / period + true_range
    smoothed_plus = smoothed_plus - smoothed_plus / period + plus_dm
    smoothed_minus = smoothed_minus - smoothed_minus / period + minus_dm
    dx_values.append(_calculate_dx(smoothed_tr, smoothed_plus, smoothed_minus))

  if len(dx_values) < period:
    return None
  adx = sum(dx_values[:period]) / period
  for dx in dx_values[period:]:
    adx = (adx * (period - 1) + dx) / period
  return adx


def _calculate_dx(smoothed_tr: float, smoothed_plus: float, smoothed_minus: float) -> float:
  if smoothed_tr == 0:
    return 0.0
  plus_di = 100 * smoothed_plus / smoothed_tr
  minus_di = 100 * smoothed_minus / smoothed_tr
  denominator = plus_di + minus_di
  return 0.0 if denominator == 0 else 100 * abs(plus_di - minus_di) / denominator
