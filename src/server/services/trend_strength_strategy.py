"""Deterministic V1 trend-strength evaluation over daily A-share bars."""

from __future__ import annotations

import math
from dataclasses import dataclass, replace
from datetime import date
from statistics import median
from typing import Iterable


_BREAKOUT_MIN_PLATFORM_DAYS = 5
_BREAKOUT_BASELINE_DAYS = 20
_BREAKOUT_ATR_DAYS = 14
_BREAKOUT_CYCLE_DAYS = 20
_BREAKOUT_MAX_WAIT_DAYS = 5
_BREAKOUT_MAX_RANGE_RATIO = 0.12
_BREAKOUT_MAX_ABS_SLOPE_PER_DAY = 0.004
_BREAKOUT_MAX_PRICE_MOVE_ATR_RATIO = 1.00
_BREAKOUT_MIN_VOLUME_MEDIAN_RATIO = 0.50
_BREAKOUT_MAX_VOLUME_MEDIAN_RATIO = 2.00
_BREAKOUT_MAX_PLATFORM_MEAN_RATIO = 0.70
_BREAKOUT_MAX_PLATFORM_MEDIAN_RATIO = 0.80
_BREAKOUT_MAX_LATE_EARLY_RATIO = 0.60
_BREAKOUT_MAX_LATE_BASELINE_RATIO = 0.80
_BREAKOUT_MIN_PLATFORM_VOLUME_RATIO = 1.50
_BREAKOUT_MIN_BASELINE_VOLUME_RATIO = 1.00
_PRETREND_MIN_DAYS = 5
_PRETREND_MAX_DAYS = 15
_PRETREND_MIN_RETURN = 0.08
_PRETREND_RECENT_DAYS = 5
_PRETREND_MIN_RECENT_RETURN = 0.03
_PRETREND_MIN_END_TO_HIGH_RATIO = 0.95
_PRETREND_MIN_PLATFORM_LOCATION_RATIO = 0.90
_SCORE_NORMALIZATION = 100 / 85
_ACCELERATION_MIN_RANGE_RATIO = 0.15
_ACCELERATION_MIN_SLOPE_PER_DAY = 0.006
_ACCELERATION_MIN_RETURN = 0.15
_EXCLUDED_STOCK_CODE_PREFIXES = ("300", "301", "688")


@dataclass(frozen=True)
class TrendBar:
  trade_date: date
  open: float | None
  high: float | None
  low: float | None
  close: float | None
  pre_close: float | None
  volume: float | None
  amount: float | None
  is_suspended: bool
  risk_warning_statuses: tuple[str, ...] = ()


@dataclass(frozen=True)
class StockHistory:
  stock_code: str
  stock_name: str | None
  board: str | None
  industry: str | None
  bars: tuple[TrendBar, ...]


@dataclass(frozen=True)
class TrendEvaluation:
  stock_code: str
  eligible: bool
  candidate: bool
  exclusion_reasons: tuple[str, ...]
  signal_status: str | None
  total_score: float | None
  rank: int | None
  score_breakdown: dict[str, float]
  metrics: dict[str, float | int | str | bool | None]
  industry_snapshot: dict[str, float | int | str | None]
  risk_level: str | None = None
  risk_flags: tuple[str, ...] = ()


@dataclass(frozen=True)
class _Features:
  close: float
  low: float
  volume: float
  ma20: float
  ma60: float
  ma120: float
  slope20_5: float
  near60: float
  near120: float
  return20: float
  return60: float
  amount20: float
  atr_ratio: float
  max_drawdown60: float
  high60_prev: float
  avg_volume20_prev: float
  breakout_volume_ratio: float
  pullback_volume_ratio: float
  wait_volume_ratio: float
  max_return_10d_30d: float
  high_close20: float
  platform_start_date: date | None
  platform_end_date: date | None
  platform_days: int
  platform_upper_high: float | None
  platform_range_ratio: float
  platform_slope_per_day: float
  platform_price_move_tolerance: float
  platform_max_close_return: float
  platform_max_body_return: float
  platform_min_volume_median_ratio: float
  platform_max_volume_median_ratio: float
  platform_price_consistent: bool
  platform_volume_consistent: bool
  platform_volume_mean_ratio: float
  platform_volume_median_ratio: float
  platform_volume_contraction_ratio: float
  platform_late_baseline_ratio: float
  pretrend_start_date: date | None
  pretrend_end_date: date | None
  pretrend_days: int
  pretrend_return: float
  pretrend_recent_return: float
  pretrend_end_to_high_ratio: float
  pretrend_higher_high: bool
  pretrend_higher_low: bool
  platform_location_ratio: float
  pretrend_valid: bool
  platform_breakout_volume_ratio: float
  breakout_baseline_volume_ratio: float
  platform_shrink_mode: str | None
  breakout_attempted_intraday: bool
  breakout_close_confirmed: bool
  breakout_platform_valid: bool
  platform_ready: bool
  valid_breakout_cycle: bool
  latest_valid_breakout_date: date | None
  latest_valid_breakout_age: int | None


@dataclass(frozen=True)
class _PretrendSetup:
  start_index: int
  end_index: int
  start_date: date
  end_date: date
  days: int
  return_ratio: float
  recent_return_ratio: float
  upper_high: float
  end_to_high_ratio: float
  higher_high: bool
  higher_low: bool
  platform_location_ratio: float

  @property
  def valid(self) -> bool:
    return (
      self.return_ratio >= _PRETREND_MIN_RETURN
      and self.recent_return_ratio >= _PRETREND_MIN_RECENT_RETURN
      and self.higher_high
      and self.higher_low
      and self.end_to_high_ratio >= _PRETREND_MIN_END_TO_HIGH_RATIO
      and self.platform_location_ratio >= _PRETREND_MIN_PLATFORM_LOCATION_RATIO
    )


@dataclass(frozen=True)
class _PlatformSetup:
  start_index: int
  end_index: int
  start_date: date
  end_date: date
  upper_high: float
  lower_low: float
  range_ratio: float
  slope_per_day: float
  price_move_tolerance: float
  max_close_return: float
  max_body_return: float
  min_volume_median_ratio: float
  max_volume_median_ratio: float
  platform_volume: float
  baseline_trimmed_mean: float
  baseline_median: float
  volume_mean_ratio: float
  volume_median_ratio: float
  volume_contraction_ratio: float
  late_baseline_ratio: float
  pretrend: _PretrendSetup | None

  @property
  def valid(self) -> bool:
    overall_low = (
      self.volume_mean_ratio <= _BREAKOUT_MAX_PLATFORM_MEAN_RATIO
      and self.volume_median_ratio <= _BREAKOUT_MAX_PLATFORM_MEDIAN_RATIO
    )
    internal_shrink = (
      self.volume_contraction_ratio <= _BREAKOUT_MAX_LATE_EARLY_RATIO
      and self.late_baseline_ratio <= _BREAKOUT_MAX_LATE_BASELINE_RATIO
    )
    stable_price = (
      self.range_ratio <= _BREAKOUT_MAX_RANGE_RATIO
      and abs(self.slope_per_day) <= _BREAKOUT_MAX_ABS_SLOPE_PER_DAY
      and self.price_consistent
    )
    return stable_price and self.volume_consistent and (
      overall_low or internal_shrink
    )

  @property
  def price_consistent(self) -> bool:
    return (
      self.max_close_return <= self.price_move_tolerance
      and self.max_body_return <= self.price_move_tolerance
    )

  @property
  def volume_consistent(self) -> bool:
    return (
      self.min_volume_median_ratio >= _BREAKOUT_MIN_VOLUME_MEDIAN_RATIO
      and self.max_volume_median_ratio <= _BREAKOUT_MAX_VOLUME_MEDIAN_RATIO
    )

  @property
  def pretrend_valid(self) -> bool:
    return self.pretrend is not None and self.pretrend.valid

  @property
  def shrink_mode(self) -> str | None:
    if (
      self.volume_mean_ratio <= _BREAKOUT_MAX_PLATFORM_MEAN_RATIO
      and self.volume_median_ratio <= _BREAKOUT_MAX_PLATFORM_MEDIAN_RATIO
    ):
      return "overall_low"
    if (
      self.volume_contraction_ratio <= _BREAKOUT_MAX_LATE_EARLY_RATIO
      and self.late_baseline_ratio <= _BREAKOUT_MAX_LATE_BASELINE_RATIO
    ):
      return "internal_shrink"
    return None


@dataclass(frozen=True)
class _BreakoutEvent:
  index: int
  setup: _PlatformSetup
  intraday_attempted: bool
  close_confirmed: bool
  platform_volume_ratio: float
  baseline_volume_ratio: float

  @property
  def valid(self) -> bool:
    return (
      self.setup.valid
      and self.setup.pretrend_valid
      and self.close_confirmed
      and self.platform_volume_ratio >= _BREAKOUT_MIN_PLATFORM_VOLUME_RATIO
      and self.baseline_volume_ratio >= _BREAKOUT_MIN_BASELINE_VOLUME_RATIO
    )


@dataclass(frozen=True)
class _BreakoutContext:
  setup: _PlatformSetup | None
  current_event: _BreakoutEvent | None
  latest_valid_event: _BreakoutEvent | None
  current_index: int

  @property
  def platform_ready(self) -> bool:
    return (
      self.setup is not None
      and self.setup.valid
      and self.setup.pretrend_valid
    )

  @property
  def valid_cycle(self) -> bool:
    event = self.latest_valid_event
    return event is not None and self.current_index - event.index <= _BREAKOUT_CYCLE_DAYS


class _PlatformSeries:
  def __init__(self, bars: tuple[TrendBar, ...]) -> None:
    self.bars = bars
    self.opens = tuple(
      float(bar.open) if bar.open is not None and float(bar.open) > 0 else 0.0
      for bar in bars
    )
    self.closes = tuple(_close(bar) for bar in bars)
    self.highs = tuple(_high(bar) for bar in bars)
    self.lows = tuple(_low(bar) for bar in bars)
    self.volumes = tuple(float(bar.volume or 0) for bar in bars)
    self.volume_prefix = _prefix_sums(self.volumes)
    self.close_prefix = _prefix_sums(self.closes)
    self.weighted_close_prefix = _prefix_sums(tuple(
      index * value for index, value in enumerate(self.closes)
    ))
    self.baselines: dict[int, tuple[float, float]] = {}
    self.price_tolerances: dict[int, float] = {}
    self.volume_consistency: dict[tuple[int, int], tuple[float, float]] = {}

  def first_price_valid_start(self, end_index: int, reset_index: int) -> int:
    start_index = max(_BREAKOUT_BASELINE_DAYS, reset_index)
    latest_start = end_index - _BREAKOUT_MIN_PLATFORM_DAYS + 1
    while start_index <= latest_start:
      if self._range_ratio(start_index, end_index) <= _BREAKOUT_MAX_RANGE_RATIO:
        return start_index
      start_index += 1
    return latest_start + 1

  def volume_valid(self, start_index: int, end_index: int) -> bool:
    mean_volume, late_volume, early_volume = self._platform_volumes(
      start_index, end_index,
    )
    trimmed_mean, baseline_median = self._baseline(start_index)
    overall_low = (
      _ratio(mean_volume, trimmed_mean) <= _BREAKOUT_MAX_PLATFORM_MEAN_RATIO
      and _ratio(mean_volume, baseline_median) <= _BREAKOUT_MAX_PLATFORM_MEDIAN_RATIO
    )
    internal_shrink = (
      _ratio(late_volume, early_volume) <= _BREAKOUT_MAX_LATE_EARLY_RATIO
      and _ratio(late_volume, trimmed_mean) <= _BREAKOUT_MAX_LATE_BASELINE_RATIO
    )
    min_ratio, max_ratio = self._volume_consistency(start_index, end_index)
    consistent = (
      min_ratio >= _BREAKOUT_MIN_VOLUME_MEDIAN_RATIO
      and max_ratio <= _BREAKOUT_MAX_VOLUME_MEDIAN_RATIO
    )
    return consistent and (overall_low or internal_shrink)

  def setup(self, start_index: int, end_index: int) -> _PlatformSetup:
    mean_volume, late_volume, early_volume = self._platform_volumes(
      start_index, end_index,
    )
    trimmed_mean, baseline_median = self._baseline(start_index)
    upper_high = max(self.highs[start_index:end_index + 1])
    lower_low = min(self.lows[start_index:end_index + 1])
    platform_mean_close = self._mean(self.close_prefix, start_index, end_index)
    tolerance, max_close_return, max_body_return = self._price_consistency(
      start_index, end_index,
    )
    min_volume_ratio, max_volume_ratio = self._volume_consistency(
      start_index, end_index,
    )
    return _PlatformSetup(
      start_index=start_index,
      end_index=end_index,
      start_date=self.bars[start_index].trade_date,
      end_date=self.bars[end_index].trade_date,
      upper_high=upper_high,
      lower_low=lower_low,
      range_ratio=upper_high / lower_low - 1,
      slope_per_day=self._slope(start_index, end_index),
      price_move_tolerance=tolerance,
      max_close_return=max_close_return,
      max_body_return=max_body_return,
      min_volume_median_ratio=min_volume_ratio,
      max_volume_median_ratio=max_volume_ratio,
      platform_volume=mean_volume,
      baseline_trimmed_mean=trimmed_mean,
      baseline_median=baseline_median,
      volume_mean_ratio=_ratio(mean_volume, trimmed_mean),
      volume_median_ratio=_ratio(mean_volume, baseline_median),
      volume_contraction_ratio=_ratio(late_volume, early_volume),
      late_baseline_ratio=_ratio(late_volume, trimmed_mean),
      pretrend=self._pretrend_setup(start_index, platform_mean_close),
    )

  def _pretrend_setup(
    self,
    platform_start_index: int,
    platform_mean_close: float,
  ) -> _PretrendSetup | None:
    fallback = None
    maximum_days = min(_PRETREND_MAX_DAYS, platform_start_index)
    for days in range(maximum_days, _PRETREND_MIN_DAYS - 1, -1):
      setup = self._build_pretrend(
        platform_start_index - days,
        platform_start_index - 1,
        platform_mean_close,
      )
      fallback = fallback or setup
      if setup.valid:
        return setup
    return fallback

  def _build_pretrend(
    self,
    start_index: int,
    end_index: int,
    platform_mean_close: float,
  ) -> _PretrendSetup:
    split_index = start_index + (end_index - start_index + 1) // 2
    recent_start_index = end_index - _PRETREND_RECENT_DAYS + 1
    upper_high = max(self.highs[start_index:end_index + 1])
    return _PretrendSetup(
      start_index=start_index,
      end_index=end_index,
      start_date=self.bars[start_index].trade_date,
      end_date=self.bars[end_index].trade_date,
      days=end_index - start_index + 1,
      return_ratio=self.closes[end_index] / self.closes[start_index] - 1,
      recent_return_ratio=(
        self.closes[end_index] / self.closes[recent_start_index] - 1
      ),
      upper_high=upper_high,
      end_to_high_ratio=_ratio(self.closes[end_index], upper_high),
      higher_high=(
        max(self.highs[split_index:end_index + 1])
        > max(self.highs[start_index:split_index])
      ),
      higher_low=(
        min(self.lows[split_index:end_index + 1])
        > min(self.lows[start_index:split_index])
      ),
      platform_location_ratio=_ratio(platform_mean_close, upper_high),
    )

  def _platform_volumes(
    self, start_index: int, end_index: int,
  ) -> tuple[float, float, float]:
    length = end_index - start_index + 1
    split_index = start_index + (length + 1) // 2
    return (
      self._mean(self.volume_prefix, start_index, end_index),
      self._mean(self.volume_prefix, split_index, end_index),
      self._mean(self.volume_prefix, start_index, split_index - 1),
    )

  def _baseline(self, start_index: int) -> tuple[float, float]:
    if start_index not in self.baselines:
      volumes = sorted(self.volumes[start_index - _BREAKOUT_BASELINE_DAYS:start_index])
      self.baselines[start_index] = (_mean(volumes[1:-1]), float(median(volumes)))
    return self.baselines[start_index]

  def _price_consistency(
    self,
    start_index: int,
    end_index: int,
  ) -> tuple[float, float, float]:
    tolerance = self._price_tolerance(start_index)
    close_returns = (
      abs(_ratio(self.closes[index], self._previous_close(index)) - 1)
      for index in range(start_index, end_index + 1)
    )
    body_returns = (
      abs(_ratio(self.closes[index], self.opens[index]) - 1)
      for index in range(start_index, end_index + 1)
    )
    return tolerance, max(close_returns), max(body_returns)

  def _price_tolerance(self, start_index: int) -> float:
    if start_index not in self.price_tolerances:
      ranges = []
      for index in range(start_index - _BREAKOUT_ATR_DAYS, start_index):
        previous = self._previous_close(index)
        ranges.append(max(
          self.highs[index] - self.lows[index],
          abs(self.highs[index] - previous),
          abs(self.lows[index] - previous),
        ))
      atr_ratio = _ratio(_mean(ranges), self.closes[start_index - 1])
      self.price_tolerances[start_index] = (
        atr_ratio * _BREAKOUT_MAX_PRICE_MOVE_ATR_RATIO
      )
    return self.price_tolerances[start_index]

  def _previous_close(self, index: int) -> float:
    pre_close = self.bars[index].pre_close
    if pre_close is not None and float(pre_close) > 0:
      return float(pre_close)
    return self.closes[index - 1]

  def _volume_consistency(
    self,
    start_index: int,
    end_index: int,
  ) -> tuple[float, float]:
    key = (start_index, end_index)
    if key not in self.volume_consistency:
      values = self.volumes[start_index:end_index + 1]
      middle = float(median(values))
      self.volume_consistency[key] = (
        _ratio(min(values), middle),
        _ratio(max(values), middle),
      )
    return self.volume_consistency[key]

  def _range_ratio(self, start_index: int, end_index: int) -> float:
    upper_high = max(self.highs[start_index:end_index + 1])
    lower_low = min(self.lows[start_index:end_index + 1])
    return upper_high / lower_low - 1

  def _slope(self, start_index: int, end_index: int) -> float:
    length = end_index - start_index + 1
    sum_close = _range_sum(self.close_prefix, start_index, end_index)
    weighted = _range_sum(self.weighted_close_prefix, start_index, end_index)
    local_weighted = weighted - start_index * sum_close
    x_mean = (length - 1) / 2
    denominator = length * (length * length - 1) / 12
    slope = (local_weighted - x_mean * sum_close) / denominator
    return slope / (sum_close / length)

  @staticmethod
  def _mean(prefix: tuple[float, ...], start_index: int, end_index: int) -> float:
    return _range_sum(prefix, start_index, end_index) / (end_index - start_index + 1)


def clip01(value: float) -> float:
  return max(0.0, min(1.0, value))


def linear(value: float, low: float, high: float) -> float:
  if high <= low:
    raise ValueError("high must be greater than low")
  return clip01((value - low) / (high - low))


def band(value: float, bad_low: float, good_low: float, good_high: float, bad_high: float) -> float:
  if value <= bad_low or value >= bad_high:
    return 0.0
  if good_low <= value <= good_high:
    return 1.0
  if value < good_low:
    return (value - bad_low) / (good_low - bad_low)
  return (bad_high - value) / (bad_high - good_high)


class TrendStrengthStrategy:
  """Apply the documented V1 filters, scores, and labels without I/O."""

  version = "v1.13"

  def evaluate(
    self,
    histories: Iterable[StockHistory],
    hs300_bars: Iterable[TrendBar],
  ) -> list[TrendEvaluation]:
    index_return60 = _return(hs300_bars, 60)
    drafts = [self._evaluate_base(history) for history in histories]
    rs_values = self._rs_values(drafts, index_return60)
    industry_scores = _industry_scores(drafts)
    evaluated = [
      self._evaluate_candidate(draft, rs_values, industry_scores)
      for draft in drafts
    ]
    return _rank_candidates(evaluated)

  def _evaluate_base(self, history: StockHistory) -> _Draft:
    reasons = _base_exclusions(history)
    if reasons:
      return _Draft(history, False, tuple(reasons), None)
    return _Draft(history, True, (), _features(_valid_bars(history.bars)))

  def _rs_values(self, drafts: list[_Draft], index_return60: float) -> dict[str, tuple[float, float]]:
    values = {
      draft.history.stock_code: draft.features.return60 - index_return60
      for draft in drafts
      if draft.eligible and draft.features is not None
    }
    return {
      stock_code: (value, _percentile(value, values.values()))
      for stock_code, value in values.items()
    }

  def _evaluate_candidate(
    self,
    draft: _Draft,
    rs_values: dict[str, tuple[float, float]],
    industry_scores: dict[str, _IndustryScore],
  ) -> TrendEvaluation:
    if not draft.eligible or draft.features is None:
      return _excluded_evaluation(draft)
    rs60, rs_percentile = rs_values[draft.history.stock_code]
    reasons = _trend_exclusions(draft.features, rs_percentile)
    metrics = _metrics(draft.features, rs60, rs_percentile)
    industry = industry_scores.get(draft.history.industry or "")
    industry_snapshot = _industry_snapshot(draft.history.industry, industry)
    if reasons:
      return _non_candidate_evaluation(draft, reasons, metrics, industry_snapshot)
    signal = _signal(draft.features)
    platform_reason = _platform_exclusion_reason(draft.features, signal)
    if platform_reason is not None:
      return _non_candidate_evaluation(
        draft,
        [platform_reason],
        metrics,
        industry_snapshot,
      )
    scores = _scores(draft.features, rs_percentile, signal, industry)
    risk_level, risk_flags = _risk(draft.features)
    return TrendEvaluation(
      stock_code=draft.history.stock_code,
      eligible=True,
      candidate=True,
      exclusion_reasons=(),
      signal_status=signal,
      total_score=round(sum(scores.values()), 1),
      rank=None,
      score_breakdown=scores,
      metrics=metrics,
      industry_snapshot=industry_snapshot,
      risk_level=risk_level,
      risk_flags=risk_flags,
    )


@dataclass(frozen=True)
class _Draft:
  history: StockHistory
  eligible: bool
  reasons: tuple[str, ...]
  features: _Features | None


@dataclass(frozen=True)
class _IndustryScore:
  member_count: int
  return60_percentile: float
  return20_percentile: float
  above_ma20_ratio: float
  near_high60_ratio: float
  strength: float


def _base_exclusions(history: StockHistory) -> list[str]:
  bars = history.bars
  valid_bars = _valid_bars(bars)
  reasons: list[str] = []
  if history.stock_code.startswith(_EXCLUDED_STOCK_CODE_PREFIXES):
    reasons.append("excluded_board_prefix")
  if len(valid_bars) < 250:
    reasons.append("insufficient_history_250d")
  if any(not bar.is_suspended and not _complete_bar(bar) for bar in bars):
    reasons.append("incomplete_daily_history")
  if bars and "ST" in bars[-1].risk_warning_statuses:
    reasons.append("st_stock")
  if bars and bars[-1].is_suspended:
    reasons.append("suspended")
  if len(valid_bars) >= 6 and _return(valid_bars, 5) > 0.35:
    reasons.append("overheated_return_5d")
  if len(valid_bars) >= 20 and _mean(_amounts(valid_bars[-20:])) <= 1e8:
    reasons.append("insufficient_liquidity")
  if len(valid_bars) >= 3 and all(_is_limit_up(bar, history.board) for bar in valid_bars[-3:]):
    reasons.append("three_day_limit_up")
  return reasons


def _complete_bar(bar: TrendBar) -> bool:
  prices = (bar.high, bar.low, bar.close)
  return (
    all(value is not None and float(value) > 0 for value in prices)
    and bar.volume is not None
    and bar.amount is not None
  )


def _valid_bars(bars: tuple[TrendBar, ...]) -> tuple[TrendBar, ...]:
  return tuple(bar for bar in bars if not bar.is_suspended and _complete_bar(bar))


def _is_limit_up(bar: TrendBar, board: str | None) -> bool:
  if bar.close is None or bar.pre_close is None or bar.pre_close <= 0:
    return False
  threshold = 0.30 if board == "北交所" else 0.20 if board in {"创业板", "科创板"} else 0.10
  return round(bar.close / bar.pre_close - 1, 4) >= threshold


def _features(bars: tuple[TrendBar, ...]) -> _Features:
  ma20 = _mean(_closes(bars[-20:]))
  ma60 = _mean(_closes(bars[-60:]))
  ma120 = _mean(_closes(bars[-120:]))
  ma20_5 = _mean(_closes(bars[-25:-5]))
  close = _close(bars[-1])
  high60 = max(_highs(bars[-60:]))
  high120 = max(_highs(bars[-120:]))
  context = _breakout_context(bars)
  event = context.current_event or context.latest_valid_event
  platform = (
    context.current_event.setup
    if context.current_event is not None
    else context.setup or (event.setup if event is not None else None)
  )
  pretrend = None if platform is None else platform.pretrend
  breakout_age = (
    None
    if context.latest_valid_event is None
    else context.current_index - context.latest_valid_event.index
  )
  return _Features(
    close=close,
    low=_low(bars[-1]),
    volume=float(bars[-1].volume or 0),
    ma20=ma20,
    ma60=ma60,
    ma120=ma120,
    slope20_5=ma20 / ma20_5 - 1,
    near60=close / high60,
    near120=close / high120,
    return20=_return(bars, 20),
    return60=_return(bars, 60),
    amount20=_mean(_amounts(bars[-20:])),
    atr_ratio=_atr14(bars) / close,
    max_drawdown60=_max_drawdown(_closes(bars[-60:])),
    high60_prev=max(_highs(bars[-61:-1])),
    avg_volume20_prev=_mean(_volumes(bars[-21:-1])),
    breakout_volume_ratio=_ratio(float(bars[-1].volume or 0), _mean(_volumes(bars[-21:-1]))),
    pullback_volume_ratio=_ratio(_mean(_volumes(bars[-3:])), _mean(_volumes(bars[-23:-3]))),
    wait_volume_ratio=_ratio(_mean(_volumes(bars[-5:])), _mean(_volumes(bars[-25:-5]))),
    max_return_10d_30d=max(_return(bars[index - 10:index + 1], 10) for index in range(len(bars) - 30, len(bars))),
    high_close20=max(_closes(bars[-20:])),
    platform_start_date=None if platform is None else platform.start_date,
    platform_end_date=None if platform is None else platform.end_date,
    platform_days=0 if platform is None else platform.end_index - platform.start_index + 1,
    platform_upper_high=None if platform is None else platform.upper_high,
    platform_range_ratio=0.0 if platform is None else platform.range_ratio,
    platform_slope_per_day=0.0 if platform is None else platform.slope_per_day,
    platform_price_move_tolerance=(
      0.0 if platform is None else platform.price_move_tolerance
    ),
    platform_max_close_return=(
      0.0 if platform is None else platform.max_close_return
    ),
    platform_max_body_return=(
      0.0 if platform is None else platform.max_body_return
    ),
    platform_min_volume_median_ratio=(
      0.0 if platform is None else platform.min_volume_median_ratio
    ),
    platform_max_volume_median_ratio=(
      0.0 if platform is None else platform.max_volume_median_ratio
    ),
    platform_price_consistent=(
      platform is not None and platform.price_consistent
    ),
    platform_volume_consistent=(
      platform is not None and platform.volume_consistent
    ),
    platform_volume_mean_ratio=0.0 if platform is None else platform.volume_mean_ratio,
    platform_volume_median_ratio=0.0 if platform is None else platform.volume_median_ratio,
    platform_volume_contraction_ratio=(
      0.0 if platform is None else platform.volume_contraction_ratio
    ),
    platform_late_baseline_ratio=0.0 if platform is None else platform.late_baseline_ratio,
    pretrend_start_date=None if pretrend is None else pretrend.start_date,
    pretrend_end_date=None if pretrend is None else pretrend.end_date,
    pretrend_days=0 if pretrend is None else pretrend.days,
    pretrend_return=0.0 if pretrend is None else pretrend.return_ratio,
    pretrend_recent_return=(
      0.0 if pretrend is None else pretrend.recent_return_ratio
    ),
    pretrend_end_to_high_ratio=(
      0.0 if pretrend is None else pretrend.end_to_high_ratio
    ),
    pretrend_higher_high=False if pretrend is None else pretrend.higher_high,
    pretrend_higher_low=False if pretrend is None else pretrend.higher_low,
    platform_location_ratio=(
      0.0 if pretrend is None else pretrend.platform_location_ratio
    ),
    pretrend_valid=platform is not None and platform.pretrend_valid,
    platform_breakout_volume_ratio=0.0 if event is None else event.platform_volume_ratio,
    breakout_baseline_volume_ratio=0.0 if event is None else event.baseline_volume_ratio,
    platform_shrink_mode=None if platform is None else platform.shrink_mode,
    breakout_attempted_intraday=(
      context.current_event is not None and context.current_event.intraday_attempted
    ),
    breakout_close_confirmed=(
      context.current_event is not None and context.current_event.close_confirmed
    ),
    breakout_platform_valid=(
      context.current_event is not None and context.current_event.valid
    ),
    platform_ready=context.platform_ready,
    valid_breakout_cycle=context.valid_cycle,
    latest_valid_breakout_date=(
      None
      if context.latest_valid_event is None
      else bars[context.latest_valid_event.index].trade_date
    ),
    latest_valid_breakout_age=breakout_age,
  )


def _breakout_context(bars: tuple[TrendBar, ...]) -> _BreakoutContext:
  series = _PlatformSeries(bars)
  active: _PlatformSetup | None = None
  latest_valid: _BreakoutEvent | None = None
  reset_index = _BREAKOUT_BASELINE_DAYS
  frozen = False
  wait_days = 0
  current_event: _BreakoutEvent | None = None
  first_breakout_index = _BREAKOUT_BASELINE_DAYS + _BREAKOUT_MIN_PLATFORM_DAYS
  for index in range(first_breakout_index, len(bars)):
    if active is not None and frozen and wait_days >= _BREAKOUT_MAX_WAIT_DAYS:
      active = None
      reset_index = index
      frozen = False
      wait_days = 0
    if active is None:
      reset_index = series.first_price_valid_start(index - 1, reset_index)
      active = _longest_platform_ending_at(series, index - 1, reset_index)
    if active is not None and active.end_index == index - 1:
      frozen = False
      wait_days = 0
    event = None if active is None else _breakout_event(active, bars[index], index)
    if index == len(bars) - 1:
      current_event = event
    if event is not None and event.close_confirmed:
      if event.valid:
        latest_valid = event
      active = None
      reset_index = index + 1
      frozen = False
      wait_days = 0
      continue
    if event is not None and event.intraday_attempted:
      frozen = True
      wait_days += 1
      continue
    if active is not None and frozen:
      wait_days += 1
      if _close(bars[index]) < active.lower_low or wait_days > _BREAKOUT_MAX_WAIT_DAYS:
        active = None
        reset_index = index + 1
        frozen = False
        wait_days = 0
      continue
    if active is not None:
      extended = series.setup(active.start_index, index)
      longest = _longest_platform_ending_at(series, index, reset_index)
      extended = _preferred_platform(extended, longest)
      if extended.valid:
        active = extended
      else:
        active = None
        frozen = False
        wait_days = 0
  if active is None and reset_index <= len(bars) - _BREAKOUT_MIN_PLATFORM_DAYS:
    reset_index = series.first_price_valid_start(len(bars) - 1, reset_index)
    active = _longest_platform_ending_at(series, len(bars) - 1, reset_index)
  return _BreakoutContext(active, current_event, latest_valid, len(bars) - 1)


def _longest_platform_ending_at(
  series: _PlatformSeries,
  end_index: int,
  reset_index: int,
) -> _PlatformSetup | None:
  latest_start = end_index - _BREAKOUT_MIN_PLATFORM_DAYS + 1
  fallback = None
  for start_index in range(max(_BREAKOUT_BASELINE_DAYS, reset_index), latest_start + 1):
    if series.volume_valid(start_index, end_index):
      setup = series.setup(start_index, end_index)
      if setup.valid:
        fallback = fallback or setup
        if setup.pretrend_valid:
          return setup
  return fallback


def _preferred_platform(
  current: _PlatformSetup,
  candidate: _PlatformSetup | None,
) -> _PlatformSetup:
  if candidate is None:
    return current
  if candidate.valid and not current.valid:
    return candidate
  if candidate.valid != current.valid:
    return current
  if candidate.pretrend_valid != current.pretrend_valid:
    return candidate if candidate.pretrend_valid else current
  return candidate if candidate.start_index < current.start_index else current


def _platform_setup(
  bars: tuple[TrendBar, ...],
  start_index: int,
  end_index: int,
) -> _PlatformSetup:
  return _PlatformSeries(bars).setup(start_index, end_index)


def _breakout_event(
  setup: _PlatformSetup,
  bar: TrendBar,
  index: int,
) -> _BreakoutEvent | None:
  intraday_attempted = _high(bar) > setup.upper_high
  close_confirmed = _close(bar) > setup.upper_high
  if not intraday_attempted and not close_confirmed:
    return None
  volume = float(bar.volume or 0)
  return _BreakoutEvent(
    index=index,
    setup=setup,
    intraday_attempted=intraday_attempted,
    close_confirmed=close_confirmed,
    platform_volume_ratio=_ratio(volume, setup.platform_volume),
    baseline_volume_ratio=_ratio(volume, setup.baseline_trimmed_mean),
  )


def _trend_exclusions(features: _Features, rs_percentile: float) -> list[str]:
  checks = {
    "rs60_percentile": rs_percentile >= 0.80,
    "max_drawdown60": features.max_drawdown60 < 0.20,
    "atr14_ratio": features.atr_ratio < 0.08,
  }
  return [name for name, passed in checks.items() if not passed]


def _signal(features: _Features) -> str:
  if features.breakout_platform_valid:
    return "BREAKOUT"
  return "WAIT"


def _platform_exclusion_reason(features: _Features, signal: str) -> str | None:
  if features.platform_start_date is not None and not features.pretrend_valid:
    return "no_pre_platform_uptrend"
  if features.breakout_close_confirmed and not features.breakout_platform_valid:
    if features.platform_shrink_mode is None:
      return "breakout_without_shrinking_platform"
    return "breakout_volume_not_confirmed"
  if signal == "WAIT" and not features.platform_ready:
    return "no_valid_shrinking_platform"
  return None


def _trend_acceleration(features: _Features) -> bool:
  return (
    features.platform_range_ratio > _ACCELERATION_MIN_RANGE_RATIO
    and features.platform_slope_per_day > _ACCELERATION_MIN_SLOPE_PER_DAY
    and max(features.return20, features.max_return_10d_30d)
    >= _ACCELERATION_MIN_RETURN
  )


def is_valid_breakout(bars: Iterable[TrendBar]) -> bool:
  valid_bars = _valid_bars(tuple(bars))
  return len(valid_bars) >= 61 and _features(valid_bars).breakout_platform_valid


def breakout_evidence(bars: Iterable[TrendBar]) -> dict[str, float | int | str | bool | None]:
  valid_bars = _valid_bars(tuple(bars))
  if len(valid_bars) < 61:
    return {}
  features = _features(valid_bars)
  return {
    "platform_start_date": (
      None if features.platform_start_date is None else str(features.platform_start_date)
    ),
    "platform_end_date": (
      None if features.platform_end_date is None else str(features.platform_end_date)
    ),
    "platform_days": features.platform_days,
    "platform_upper_high": features.platform_upper_high,
    "platform_price_move_tolerance": features.platform_price_move_tolerance,
    "platform_max_close_return": features.platform_max_close_return,
    "platform_max_body_return": features.platform_max_body_return,
    "platform_min_volume_median_ratio": features.platform_min_volume_median_ratio,
    "platform_max_volume_median_ratio": features.platform_max_volume_median_ratio,
    "platform_price_consistent": features.platform_price_consistent,
    "platform_volume_consistent": features.platform_volume_consistent,
    "pretrend_start_date": (
      None if features.pretrend_start_date is None else str(features.pretrend_start_date)
    ),
    "pretrend_end_date": (
      None if features.pretrend_end_date is None else str(features.pretrend_end_date)
    ),
    "pretrend_return": features.pretrend_return,
    "pretrend_recent_return": features.pretrend_recent_return,
    "pretrend_valid": features.pretrend_valid,
    "platform_breakout_volume_ratio": features.platform_breakout_volume_ratio,
    "breakout_baseline_volume_ratio": features.breakout_baseline_volume_ratio,
    "breakout_platform_valid": features.breakout_platform_valid,
    "platform_ready": features.platform_ready,
  }


def _industry_scores(drafts: list[_Draft]) -> dict[str, _IndustryScore]:
  groups: dict[str, list[_Features]] = {}
  for draft in drafts:
    industry = draft.history.industry
    if draft.eligible and draft.features is not None and industry:
      groups.setdefault(industry, []).append(draft.features)
  summaries = {
    industry: _industry_summary(features)
    for industry, features in groups.items()
    if len(features) >= 5
  }
  return _industry_percentiles(summaries)


def _industry_summary(features: list[_Features]) -> tuple[int, float, float, float, float]:
  return (
    len(features),
    float(median(feature.return60 for feature in features)),
    float(median(feature.return20 for feature in features)),
    sum(feature.close > feature.ma20 for feature in features) / len(features),
    sum(feature.near60 >= 0.95 for feature in features) / len(features),
  )


def _industry_percentiles(
  summaries: dict[str, tuple[int, float, float, float, float]],
) -> dict[str, _IndustryScore]:
  return60 = [summary[1] for summary in summaries.values()]
  return20 = [summary[2] for summary in summaries.values()]
  result: dict[str, _IndustryScore] = {}
  for industry, summary in summaries.items():
    pct60 = _percentile(summary[1], return60)
    pct20 = _percentile(summary[2], return20)
    strength = pct60 * 0.45 + pct20 * 0.25 + summary[3] * 0.20 + summary[4] * 0.10
    result[industry] = _IndustryScore(summary[0], pct60, pct20, summary[3], summary[4], strength)
  return result


def _scores(
  features: _Features,
  rs_percentile: float,
  signal: str,
  industry: _IndustryScore | None,
) -> dict[str, float]:
  trend = _trend_score(features)
  structure = _structure_score(features, signal)
  industry_score = 15 * industry.strength if industry is not None else 0.0
  stability = _stability_score(features)
  raw_scores = {
    "trend": trend,
    "relative_strength": 20 * linear(rs_percentile, 0.80, 1.00),
    "near_high": 8 * linear(features.near60, 0.95, 1.00) + 7 * linear(features.near120, 0.90, 1.00),
    "volume": 3 * clip01(math.log10(features.amount20 / 1e8)) + structure,
    "industry": industry_score,
    "stability": stability,
  }
  return {
    name: round(score * _SCORE_NORMALIZATION, 4)
    for name, score in raw_scores.items()
  }


def _trend_score(features: _Features) -> float:
  distance = band(features.close / features.ma20 - 1, -0.000001, 0.0, 0.08, 0.15)
  return (
    5 * linear(features.slope20_5, 0.0, 0.03)
    + 5 * distance
  )


def _structure_score(features: _Features, signal: str) -> float:
  if signal == "BREAKOUT":
    return 12 * band(features.platform_breakout_volume_ratio, 1.20, 1.50, 2.50, 4.00)
  return 12 * band(features.wait_volume_ratio, 0.40, 0.80, 1.80, 3.00)


def _stability_score(features: _Features) -> float:
  drawdown = 6 * (1 - linear(features.max_drawdown60, 0.05, 0.20))
  atr = 4 * band(features.atr_ratio, 0.005, 0.020, 0.050, 0.080)
  return drawdown + atr


def _risk(features: _Features) -> tuple[str, tuple[str, ...]]:
  flags = []
  if features.atr_ratio >= 0.06:
    flags.append("HIGH_VOLATILITY")
  if features.max_drawdown60 >= 0.18:
    flags.append("NEAR_DRAWDOWN_LIMIT")
  if features.max_return_10d_30d >= 0.60:
    flags.append("RECENT_EXTREME_MOMENTUM")
  points = len([flag for flag in flags if flag != "RECENT_EXTREME_MOMENTUM"])
  points += 2 if "RECENT_EXTREME_MOMENTUM" in flags else 0
  level = "NORMAL" if points == 0 else "ELEVATED" if points == 1 else "HIGH"
  return level, tuple(flags)


def _excluded_evaluation(draft: _Draft) -> TrendEvaluation:
  return TrendEvaluation(
    stock_code=draft.history.stock_code,
    eligible=False,
    candidate=False,
    exclusion_reasons=draft.reasons,
    signal_status=None,
    total_score=None,
    rank=None,
    score_breakdown={},
    metrics={"history_days": len(draft.history.bars)},
    industry_snapshot={"industry": draft.history.industry},
  )


def _metrics(
  features: _Features,
  rs60: float,
  rs_percentile: float,
) -> dict[str, float | int | str | bool | None]:
  return {
    "close": features.close,
    "ma20": features.ma20,
    "ma60": features.ma60,
    "ma120": features.ma120,
    "slope20_5": features.slope20_5,
    "near60": features.near60,
    "near120": features.near120,
    "return20": features.return20,
    "return60": features.return60,
    "rs60": rs60,
    "rs_percentile": rs_percentile,
    "amount20": features.amount20,
    "atr_ratio": features.atr_ratio,
    "max_drawdown60": features.max_drawdown60,
    "high60_prev": features.high60_prev,
    "avg_volume20_prev": features.avg_volume20_prev,
    "pullback_volume_ratio": features.pullback_volume_ratio,
    "breakout_volume_ratio": features.breakout_volume_ratio,
    "wait_volume_ratio": features.wait_volume_ratio,
    "max_return_10d_30d": features.max_return_10d_30d,
    "breakout_platform_min_days": _BREAKOUT_MIN_PLATFORM_DAYS,
    "breakout_baseline_days": _BREAKOUT_BASELINE_DAYS,
    "platform_start_date": (
      None if features.platform_start_date is None else str(features.platform_start_date)
    ),
    "platform_end_date": (
      None if features.platform_end_date is None else str(features.platform_end_date)
    ),
    "platform_days": features.platform_days,
    "platform_upper_high": features.platform_upper_high,
    "platform_range_ratio": features.platform_range_ratio,
    "platform_slope_per_day": features.platform_slope_per_day,
    "platform_price_move_tolerance": features.platform_price_move_tolerance,
    "platform_max_close_return": features.platform_max_close_return,
    "platform_max_body_return": features.platform_max_body_return,
    "platform_min_volume_median_ratio": features.platform_min_volume_median_ratio,
    "platform_max_volume_median_ratio": features.platform_max_volume_median_ratio,
    "platform_price_consistent": features.platform_price_consistent,
    "platform_volume_consistent": features.platform_volume_consistent,
    "platform_volume_mean_ratio": features.platform_volume_mean_ratio,
    "platform_volume_median_ratio": features.platform_volume_median_ratio,
    "platform_volume_contraction_ratio": features.platform_volume_contraction_ratio,
    "platform_late_baseline_ratio": features.platform_late_baseline_ratio,
    "pretrend_start_date": (
      None if features.pretrend_start_date is None else str(features.pretrend_start_date)
    ),
    "pretrend_end_date": (
      None if features.pretrend_end_date is None else str(features.pretrend_end_date)
    ),
    "pretrend_days": features.pretrend_days,
    "pretrend_return": features.pretrend_return,
    "pretrend_recent_return": features.pretrend_recent_return,
    "pretrend_end_to_high_ratio": features.pretrend_end_to_high_ratio,
    "pretrend_higher_high": features.pretrend_higher_high,
    "pretrend_higher_low": features.pretrend_higher_low,
    "platform_location_ratio": features.platform_location_ratio,
    "pretrend_valid": features.pretrend_valid,
    "platform_breakout_volume_ratio": features.platform_breakout_volume_ratio,
    "breakout_baseline_volume_ratio": features.breakout_baseline_volume_ratio,
    "platform_shrink_mode": features.platform_shrink_mode,
    "breakout_attempted_intraday": features.breakout_attempted_intraday,
    "breakout_close_confirmed": features.breakout_close_confirmed,
    "breakout_platform_valid": features.breakout_platform_valid,
    "platform_ready": features.platform_ready,
    "valid_breakout_cycle": features.valid_breakout_cycle,
    "latest_valid_breakout_date": (
      None
      if features.latest_valid_breakout_date is None
      else str(features.latest_valid_breakout_date)
    ),
    "latest_valid_breakout_age": features.latest_valid_breakout_age,
  }


def _non_candidate_evaluation(
  draft: _Draft,
  reasons: list[str],
  metrics: dict[str, float | int | str | bool | None],
  industry_snapshot: dict[str, float | int | str | None],
) -> TrendEvaluation:
  return TrendEvaluation(
    stock_code=draft.history.stock_code,
    eligible=True,
    candidate=False,
    exclusion_reasons=tuple(reasons),
    signal_status=None,
    total_score=None,
    rank=None,
    score_breakdown={},
    metrics=metrics,
    industry_snapshot=industry_snapshot,
  )


def _industry_snapshot(industry: str | None, score: _IndustryScore | None) -> dict[str, float | int | str | None]:
  if score is None:
    return {"industry": industry, "reason": "industry_unavailable"}
  return {
    "industry": industry,
    "member_count": score.member_count,
    "return60_percentile": score.return60_percentile,
    "return20_percentile": score.return20_percentile,
    "above_ma20_ratio": score.above_ma20_ratio,
    "near_high60_ratio": score.near_high60_ratio,
    "strength": score.strength,
  }


def _rank_candidates(evaluations: list[TrendEvaluation]) -> list[TrendEvaluation]:
  candidates = sorted(
    (item for item in evaluations if item.candidate),
    key=lambda item: (
      -(item.total_score or 0),
      -float(item.metrics["rs_percentile"]),
      -float(item.metrics["amount20"]),
      item.stock_code,
    ),
  )
  ranks = {item.stock_code: index for index, item in enumerate(candidates, start=1)}
  return [replace(item, rank=ranks.get(item.stock_code)) for item in evaluations]


def _return(bars: Iterable[TrendBar], days: int) -> float:
  values = tuple(bars)
  base = _close(values[-days - 1])
  return _close(values[-1]) / base - 1 if base > 0 else 0.0


def _atr14(bars: tuple[TrendBar, ...]) -> float:
  ranges = []
  for index, bar in enumerate(bars[-14:], start=len(bars) - 14):
    previous = float(bar.pre_close) if bar.pre_close is not None else _close(bars[index - 1])
    ranges.append(max(_high(bar) - _low(bar), abs(_high(bar) - previous), abs(_low(bar) - previous)))
  return _mean(ranges)


def _max_drawdown(closes: tuple[float, ...]) -> float:
  peak = closes[0]
  drawdown = 0.0
  for close in closes:
    peak = max(peak, close)
    drawdown = max(drawdown, 1 - close / peak)
  return drawdown


def _percentile(value: float, values: Iterable[float]) -> float:
  source = tuple(values)
  return sum(candidate <= value for candidate in source) / len(source)


def _ratio(numerator: float, denominator: float) -> float:
  return numerator / denominator if denominator > 0 else 0.0


def _close(bar: TrendBar) -> float:
  return float(bar.close or 0)


def _high(bar: TrendBar) -> float:
  return float(bar.high or 0)


def _low(bar: TrendBar) -> float:
  return float(bar.low or 0)


def _closes(bars: Iterable[TrendBar]) -> tuple[float, ...]:
  return tuple(_close(bar) for bar in bars)


def _highs(bars: Iterable[TrendBar]) -> tuple[float, ...]:
  return tuple(_high(bar) for bar in bars)


def _lows(bars: Iterable[TrendBar]) -> tuple[float, ...]:
  return tuple(_low(bar) for bar in bars)


def _volumes(bars: Iterable[TrendBar]) -> tuple[float, ...]:
  return tuple(float(bar.volume or 0) for bar in bars)


def _amounts(bars: Iterable[TrendBar]) -> tuple[float, ...]:
  return tuple(float(bar.amount or 0) for bar in bars)


def _mean(values: Iterable[float]) -> float:
  source = tuple(values)
  return sum(source) / len(source)


def _prefix_sums(values: tuple[float, ...]) -> tuple[float, ...]:
  totals = [0.0]
  for value in values:
    totals.append(totals[-1] + value)
  return tuple(totals)


def _range_sum(prefix: tuple[float, ...], start_index: int, end_index: int) -> float:
  return prefix[end_index + 1] - prefix[start_index]


def _linear_slope(values: tuple[float, ...]) -> float:
  x_mean = (len(values) - 1) / 2
  y_mean = _mean(values)
  numerator = sum(
    (index - x_mean) * (value - y_mean)
    for index, value in enumerate(values)
  )
  denominator = sum((index - x_mean) ** 2 for index in range(len(values)))
  return numerator / denominator
