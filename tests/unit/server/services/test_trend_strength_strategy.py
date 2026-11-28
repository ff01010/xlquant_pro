from dataclasses import replace
from datetime import date, timedelta
from types import SimpleNamespace

from src.server.services.trend_strength_strategy import (
  StockHistory,
  TrendBar,
  TrendStrengthStrategy,
  _PlatformSeries,
  _base_exclusions,
  _breakout_context,
  _longest_platform_ending_at,
  _platform_setup,
  _signal,
)


def test_plain_st_is_excluded_but_star_st_is_not() -> None:
  bars = _history_bars(valid_platform=True)
  plain_st = replace(bars[-1], risk_warning_statuses=("ST",))
  star_st = replace(bars[-1], risk_warning_statuses=("*ST",))

  plain_reasons = _base_exclusions(_history((*bars[:-1], plain_st)))
  star_reasons = _base_exclusions(_history((*bars[:-1], star_st)))

  assert "st_stock" in plain_reasons
  assert "st_stock" not in star_reasons


def test_growth_and_star_market_code_prefixes_are_excluded() -> None:
  history = _history(_history_bars(valid_platform=True))

  for stock_code in ("300001.SZ", "301001.SZ", "688001.SH"):
    reasons = _base_exclusions(replace(history, stock_code=stock_code))
    assert "excluded_board_prefix" in reasons

  for stock_code in ("000001.SZ", "002001.SZ", "600001.SH", "603001.SH"):
    reasons = _base_exclusions(replace(history, stock_code=stock_code))
    assert "excluded_board_prefix" not in reasons


def test_shrinking_volume_platform_breakout_enters_candidate_pool() -> None:
  result = TrendStrengthStrategy().evaluate(
    [_history(_history_bars(valid_platform=True))],
    _index_bars(),
  )[0]

  assert result.candidate
  assert result.signal_status == "BREAKOUT"
  assert result.metrics["breakout_platform_valid"] is True
  assert result.metrics["pretrend_valid"] is True
  assert "slope60_20" not in result.metrics
  assert "slope120_20" not in result.metrics


def test_decline_then_platform_breakout_is_excluded_without_pretrend() -> None:
  result = TrendStrengthStrategy().evaluate(
    [_history(_decline_then_platform_breakout_bars())],
    _index_bars(),
  )[0]

  assert result.eligible
  assert not result.candidate
  assert result.signal_status is None
  assert result.exclusion_reasons == ("no_pre_platform_uptrend",)
  assert result.metrics["pretrend_valid"] is False


def test_slow_medium_and_long_averages_do_not_exclude_valid_breakout() -> None:
  bars = _slow_trend_breakout_bars()
  closes = [bar.close for bar in bars]
  ma60_change = _mean(closes[-60:]) / _mean(closes[-80:-20]) - 1
  ma120_change = _mean(closes[-120:]) / _mean(closes[-140:-20]) - 1

  result = TrendStrengthStrategy().evaluate([_history(bars)], _index_bars())[0]

  assert ma60_change <= 0.031
  assert ma120_change <= 0.02
  assert result.candidate
  assert result.signal_status == "BREAKOUT"


def test_moving_average_alignment_does_not_exclude_valid_breakout() -> None:
  bars = _non_aligned_breakout_bars()
  closes = [bar.close for bar in bars]
  ma20 = _mean(closes[-20:])
  ma60 = _mean(closes[-60:])
  ma120 = _mean(closes[-120:])

  result = TrendStrengthStrategy().evaluate([_history(bars)], _index_bars())[0]

  assert not ma20 > ma60 > ma120
  assert result.candidate
  assert result.signal_status == "BREAKOUT"


def test_distance_from_60_and_120_day_highs_does_not_exclude_breakout() -> None:
  bars = list(_history_bars(valid_platform=True))
  bars[-40] = replace(bars[-40], high=bars[-1].close / 0.85)

  result = TrendStrengthStrategy().evaluate(
    [_history(tuple(bars))],
    _index_bars(),
  )[0]

  assert result.metrics["near60"] < 0.95
  assert result.metrics["near120"] < 0.90
  assert result.candidate
  assert result.signal_status == "BREAKOUT"


def test_trend_acceleration_breakout_does_not_enter_candidate_pool() -> None:
  result = TrendStrengthStrategy().evaluate(
    [_history(_history_bars(valid_platform=False))],
    _index_bars(),
  )[0]

  assert result.eligible
  assert not result.candidate
  assert result.signal_status is None
  assert result.exclusion_reasons == ("no_valid_shrinking_platform",)
  assert result.metrics["breakout_platform_valid"] is False


def test_pullback_shape_is_waiting_instead_of_an_entry_signal() -> None:
  features = SimpleNamespace(
    breakout_platform_valid=False,
    slope20_5=0.03,
    low=9.0,
    ma20=9.0,
    close=9.1,
    pullback_volume_ratio=0.60,
    high_close20=9.5,
  )

  assert _signal(features) == "WAIT"


def test_platform_slope_is_a_hard_filter() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  for index in range(20, 25):
    close = 10.0 + (index - 20) * 0.05
    bars[index] = replace(
      bars[index],
      high=close * 1.005,
      low=close * 0.995,
      close=close,
    )

  setup = _platform_setup(tuple(bars), 20, 24)

  assert setup.slope_per_day > 0.004
  assert not setup.valid


def test_haiyangwang_impulse_cannot_be_part_of_platform() -> None:
  start = date(2026, 8, 20)
  baseline_closes = [5.90 + index * (1.25 / 19) for index in range(20)]
  bars = [
    _bar(start + timedelta(days=index), close, 35_000_000.0)
    for index, close in enumerate(baseline_closes)
  ]
  platform_rows = (
    (7.14, 7.15, 6.87, 6.90, 12_542_600.0),
    (6.81, 6.94, 6.70, 6.78, 13_174_100.0),
    (6.86, 6.86, 6.66, 6.77, 10_558_600.0),
    (6.77, 6.82, 6.58, 6.61, 10_985_386.0),
    (6.60, 7.27, 6.50, 7.27, 22_129_982.0),
    (7.13, 7.27, 6.73, 6.83, 41_298_436.0),
  )
  for offset, (open_price, high, low, close, volume) in enumerate(platform_rows):
    bars.append(TrendBar(
      trade_date=start + timedelta(days=20 + offset),
      open=open_price,
      high=high,
      low=low,
      close=close,
      pre_close=bars[-1].close,
      volume=volume,
      amount=200_000_000.0,
      is_suspended=False,
    ))

  setup = _platform_setup(tuple(bars), 20, 25)

  assert setup.range_ratio < 0.12
  assert abs(setup.slope_per_day) < 0.004
  assert setup.max_close_return > 0.09
  assert not setup.price_consistent
  assert not setup.valid


def test_platform_restarts_after_internal_price_impulse() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 9))
  bars[22] = _bar(bars[22].trade_date, 10.80, 50.0)
  bars[23] = _bar(bars[23].trade_date, 10.00, 50.0)

  setup = _longest_platform_ending_at(_PlatformSeries(tuple(bars)), 28, 20)

  assert setup is not None
  assert setup.start_index == 24
  assert setup.end_index == 28


def test_platform_price_tolerance_scales_with_pre_platform_atr() -> None:
  low_volatility = list(_platform_bars([100.0] * 20, [50.0] * 5))
  high_volatility = list(low_volatility)
  for index in range(6, 20):
    close = float(high_volatility[index].close or 0)
    high_volatility[index] = replace(
      high_volatility[index],
      high=close * 1.02,
      low=close * 0.98,
    )
  for index in range(20, 25):
    low_volatility[index] = _bar(low_volatility[index].trade_date, 10.15, 50.0)
    high_volatility[index] = _bar(high_volatility[index].trade_date, 10.15, 50.0)

  low_setup = _platform_setup(tuple(low_volatility), 20, 24)
  high_setup = _platform_setup(tuple(high_volatility), 20, 24)

  assert high_setup.price_move_tolerance > low_setup.price_move_tolerance
  assert not low_setup.price_consistent
  assert high_setup.price_consistent


def test_platform_volume_must_stay_near_its_median() -> None:
  bars = _platform_bars([100.0] * 20, [50.0, 50.0, 110.0, 50.0, 50.0])

  setup = _platform_setup(bars, 20, 24)

  assert setup.volume_mean_ratio <= 0.70
  assert setup.max_volume_median_ratio == 2.2
  assert not setup.volume_consistent
  assert not setup.valid


def test_old_rise_does_not_replace_immediate_pretrend() -> None:
  start = date(2026, 1, 1)
  baseline_closes = [9.0] * 5
  baseline_closes.extend([9.0 + index * 0.12 for index in range(10)])
  baseline_closes.extend([10.08] * 5)
  closes = baseline_closes + [10.0] * 5
  bars = tuple(
    _bar(
      start + timedelta(days=index),
      close,
      100.0 if index < 20 else 50.0,
    )
    for index, close in enumerate(closes)
  )

  setup = _platform_setup(bars, 20, 24)

  assert setup.pretrend is not None
  assert setup.pretrend.return_ratio >= 0.08
  assert setup.pretrend.recent_return_ratio < 0.03
  assert not setup.pretrend_valid


def test_platform_baseline_trims_only_one_high_and_one_low_day() -> None:
  bars = _platform_bars([100.0] * 18 + [10.0, 1000.0], [50.0] * 5)

  setup = _platform_setup(bars, 20, 24)

  assert setup.baseline_trimmed_mean == 100.0
  assert setup.volume_mean_ratio == 0.5


def test_close_must_confirm_above_platform_high_including_wicks() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  bars[22] = replace(bars[22], high=10.50)
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.40, 200.0, high=10.60))

  context = _breakout_context(tuple(bars))

  assert context.current_event is not None
  assert context.current_event.intraday_attempted
  assert not context.current_event.close_confirmed
  assert not context.current_event.valid


def test_intraday_attempt_keeps_original_platform_threshold_frozen() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  bars[22] = replace(bars[22], high=10.50)
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.40, 200.0, high=10.60))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.60, 200.0, high=10.70))

  context = _breakout_context(tuple(bars))

  assert context.current_event is not None
  assert context.current_event.setup.upper_high == 10.50
  assert context.current_event.valid


def test_invalid_extension_is_not_frozen_without_breakout_attempt() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 8.0, 50.0))

  context = _breakout_context(tuple(bars))

  assert context.current_event is None
  assert context.setup is None


def test_failed_close_confirmed_breakout_cannot_be_relabelled_next_day() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.20, 80.0))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.40, 200.0))

  context = _breakout_context(tuple(bars))

  assert context.current_event is None
  assert context.latest_valid_event is None


def test_longest_platform_is_not_replaced_by_favorable_short_window() -> None:
  bars = list(_platform_bars([100.0] * 20, [100.0] * 5 + [40.0] * 5))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.20, 100.0))

  context = _breakout_context(tuple(bars))

  assert context.current_event is not None
  assert context.current_event.setup.start_index == 20
  assert context.current_event.setup.end_index == 29
  assert context.current_event.platform_volume_ratio < 1.5
  assert not context.current_event.valid


def test_longest_search_skips_price_invalid_earlier_start() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 6))
  bars[20] = replace(bars[20], high=11.30)

  setup = _longest_platform_ending_at(_PlatformSeries(tuple(bars)), 25, 20)

  assert setup is not None
  assert setup.start_index == 21


def test_expired_breakout_is_not_reused_as_current_wait_platform() -> None:
  bars = list(_platform_bars([100.0] * 20, [50.0] * 5))
  bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.20, 200.0))
  for index in range(21):
    bars.append(_bar(bars[-1].trade_date + timedelta(days=1), 10.35 + index * 0.15, 200.0))

  context = _breakout_context(tuple(bars))

  assert context.latest_valid_event is not None
  assert not context.valid_cycle
  assert not context.platform_ready


def _history(bars: tuple[TrendBar, ...]) -> StockHistory:
  return StockHistory("600001.SH", "测试股份", "主板", "测试行业", bars)


def _history_bars(valid_platform: bool) -> tuple[TrendBar, ...]:
  start = date(2025, 1, 1)
  closes = [4.2 + index * 0.025 for index in range(229)]
  pretrend_start = closes[-1]
  closes.extend([pretrend_start * (1 + index * 0.02) for index in range(5)])
  platform_level = closes[-1] * 0.99
  platform = (
    [platform_level + (index % 3 - 1) * 0.02 for index in range(15)]
    if valid_platform
    else [platform_level - 0.7 + index * 0.15 for index in range(15)]
  )
  closes.extend(platform)
  closes.append(max(closes[-60:]) + 0.35)
  bars = []
  for index, close in enumerate(closes):
    platform_index = index - 234
    volume = 100.0
    if 0 <= platform_index < 8:
      volume = 70.0
    elif 8 <= platform_index < 15:
      volume = 50.0
    elif index == len(closes) - 1:
      volume = 240.0
    bars.append(_bar(start + timedelta(days=index), close, volume))
  return tuple(bars)


def _slow_trend_breakout_bars() -> tuple[TrendBar, ...]:
  start = date(2025, 1, 1)
  closes = [8.0 + index * 0.003 for index in range(229)]
  pretrend_start = closes[-1]
  closes.extend([pretrend_start * (1 + index * 0.02) for index in range(5)])
  platform_level = closes[-1] * 0.997
  closes.extend([
    platform_level + (index % 3 - 1) * 0.01
    for index in range(15)
  ])
  closes.append(platform_level + 0.35)
  bars = []
  for index, close in enumerate(closes):
    platform_index = index - 234
    volume = 100.0
    if 0 <= platform_index < 8:
      volume = 70.0
    elif 8 <= platform_index < 15:
      volume = 50.0
    elif index == len(closes) - 1:
      volume = 240.0
    bars.append(_bar(start + timedelta(days=index), close, volume))
  return tuple(bars)


def _decline_then_platform_breakout_bars() -> tuple[TrendBar, ...]:
  start = date(2025, 1, 1)
  closes = [10.0] * 232
  closes.extend([10.8 - index * 0.08 for index in range(10)])
  closes.extend([10.0 + (index % 3 - 1) * 0.02 for index in range(7)])
  closes.append(11.00)
  bars = []
  for index, close in enumerate(closes):
    platform_index = index - 242
    volume = 50.0 if 0 <= platform_index < 7 else 100.0
    if index == len(closes) - 1:
      volume = 240.0
    bars.append(_bar(start + timedelta(days=index), close, volume))
  return tuple(bars)


def _non_aligned_breakout_bars() -> tuple[TrendBar, ...]:
  start = date(2025, 1, 1)
  closes = [10.0] * 229
  closes.extend([9.0, 9.2, 9.4, 9.6, 9.8])
  closes.extend([9.8 + (index % 3 - 1) * 0.01 for index in range(15)])
  closes.append(10.20)
  bars = []
  for index, close in enumerate(closes):
    platform_index = index - 234
    volume = 100.0
    if 0 <= platform_index < 8:
      volume = 70.0
    elif 8 <= platform_index < 15:
      volume = 50.0
    elif index == len(closes) - 1:
      volume = 240.0
    bars.append(_bar(start + timedelta(days=index), close, volume))
  return tuple(bars)


def _mean(values: list[float]) -> float:
  return sum(values) / len(values)


def _index_bars() -> tuple[TrendBar, ...]:
  start = date(2026, 1, 1)
  return tuple(_bar(start + timedelta(days=index), 10.0, 100.0) for index in range(61))


def _platform_bars(
  baseline_volumes: list[float],
  platform_volumes: list[float],
) -> tuple[TrendBar, ...]:
  start = date(2026, 1, 1)
  volumes = baseline_volumes + platform_volumes
  baseline_closes = [9.2] * max(0, len(baseline_volumes) - 5)
  baseline_closes.extend([9.2, 9.4, 9.6, 9.8, 10.0][-len(baseline_volumes):])
  closes = baseline_closes + [10.0] * len(platform_volumes)
  return tuple(
    _bar(start + timedelta(days=index), closes[index], volume)
    for index, volume in enumerate(volumes)
  )


def _bar(
  trade_date: date,
  close: float,
  volume: float,
  high: float | None = None,
) -> TrendBar:
  return TrendBar(
    trade_date=trade_date,
    open=close,
    high=close * 1.005 if high is None else high,
    low=close * 0.995,
    close=close,
    pre_close=None,
    volume=volume,
    amount=200_000_000.0,
    is_suspended=False,
  )
