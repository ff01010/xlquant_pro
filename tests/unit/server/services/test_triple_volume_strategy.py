from __future__ import annotations

from datetime import date, timedelta

import pytest

from src.server.services.triple_volume_strategy import (
  CONSOLIDATION_ATR_RATIO_THRESHOLD,
  CONSOLIDATION_RANGE_RATIO_THRESHOLD,
  CONSOLIDATION_SLOPE_ABS_THRESHOLD,
  ConsolidationMetrics,
  TripleVolumeBar,
  TripleVolumeCandidate,
  TripleVolumePhase,
  build_candidate,
  calculate_consolidation_metrics,
  is_consolidation_setup,
  is_main_board_limit_up,
  is_triple_volume_signal,
)


def _bar(day: int, **overrides: object) -> TripleVolumeBar:
  values: dict[str, object] = {
    "trade_date": date(2026, 9, 1) + timedelta(days=day),
    "open": 10.0,
    "high": 10.8,
    "low": 9.8,
    "close": 10.5,
    "pre_close": 10.0,
    "volume": 300.0,
  }
  values.update(overrides)
  return TripleVolumeBar(**values)  # type: ignore[arg-type]


def _signal_history(
  signal: TripleVolumeBar,
  historical_close: float | None = None,
  prior_volumes: tuple[float, ...] | None = None,
) -> tuple[TripleVolumeBar, ...]:
  prior_close = historical_close if historical_close is not None else signal.pre_close
  volumes = prior_volumes or (*((120.0,) * 15), *((100.0,) * 5))
  if len(volumes) != 20:
    raise ValueError("prior_volumes must contain 20 values")
  history = tuple(
    _bar(
      offset,
      open=prior_close,
      high=prior_close * 1.01,
      low=prior_close * 0.99,
      close=prior_close,
      pre_close=prior_close,
      volume=volumes[offset + 20],
      adjustment_factor=signal.adjustment_factor,
    )
    for offset in range(-20, 0)
  )
  return (*history, signal)


def _candidate(
  previous: TripleVolumeBar,
  path: tuple[TripleVolumeBar, ...],
  stock_code: str = "000001.SZ",
) -> TripleVolumeCandidate | None:
  return build_candidate(
    stock_code,
    "平安银行",
    "银行",
    previous,
    path,
    _signal_history(path[0]),
  )


def test_signal_requires_both_volume_thresholds_and_positive_close() -> None:
  previous = _bar(-1, volume=100.0)
  signal = _bar(0, volume=300.0)
  prior_volumes = (*((900.0,) * 15), 100.0, 100.0, 100.0, 100.0, 100.0)
  history = _signal_history(signal, prior_volumes=prior_volumes)

  assert is_triple_volume_signal(signal, previous, history)
  low_volume = _bar(0, volume=299.9)
  negative_close = _bar(0, close=9.9)
  assert not is_triple_volume_signal(
    low_volume,
    previous,
    _signal_history(low_volume, prior_volumes=prior_volumes),
  )
  assert not is_triple_volume_signal(
    negative_close,
    previous,
    _signal_history(negative_close, prior_volumes=prior_volumes),
  )


def test_signal_rejects_when_only_previous_day_threshold_passes() -> None:
  previous = _bar(-1, volume=100.0)
  signal = _bar(0, volume=300.0)
  prior_volumes = (*((300.0,) * 15), 200.0, 200.0, 200.0, 200.0, 100.0)

  assert not is_triple_volume_signal(
    signal,
    previous,
    _signal_history(signal, prior_volumes=prior_volumes),
  )


def test_signal_rejects_when_only_five_day_average_threshold_passes() -> None:
  previous = _bar(-1, volume=120.0)
  signal = _bar(0, volume=300.0)
  prior_volumes = (*((200.0,) * 15), 95.0, 95.0, 95.0, 95.0, 120.0)

  assert not is_triple_volume_signal(
    signal,
    previous,
    _signal_history(signal, prior_volumes=prior_volumes),
  )


def test_candidate_exposes_previous_day_and_five_day_average_ratios() -> None:
  previous = _bar(-1, volume=80.0)
  signal = _bar(0, volume=300.0)
  prior_volumes = (*((900.0,) * 15), 120.0, 100.0, 100.0, 100.0, 80.0)

  candidate = build_candidate(
    "000001.SZ",
    "平安银行",
    "银行",
    previous,
    (signal,),
    _signal_history(signal, prior_volumes=prior_volumes),
  )

  assert candidate is not None
  assert candidate.volume_ratio == pytest.approx(3.75)
  assert candidate.five_day_average_volume_ratio == pytest.approx(3.0)


def test_signal_requires_adjusted_close_above_ma5_ma10_and_ma20() -> None:
  previous = _bar(-1, volume=100.0)
  signal = _bar(0, close=10.5, volume=300.0)

  assert not is_triple_volume_signal(
    signal,
    previous,
    _signal_history(signal, historical_close=10.8),
  )


def test_signal_moving_averages_use_adjusted_closes() -> None:
  previous = _bar(-1, volume=100.0)
  signal = _bar(0, close=10.5, volume=300.0)
  history = tuple(
    _bar(
      offset,
      close=6.0,
      pre_close=6.0,
      volume=100.0,
      adjustment_factor=2.0,
    )
    for offset in range(-20, 0)
  )

  assert not is_triple_volume_signal(signal, previous, (*history, signal))


def test_signal_requires_twenty_days_of_adjusted_close_history() -> None:
  previous = _bar(-1, volume=100.0)
  signal = _bar(0, volume=300.0)

  assert not is_triple_volume_signal(
    signal,
    previous,
    _signal_history(signal)[-20:],
  )


def test_consolidation_metrics_use_only_prior_twenty_adjusted_bars() -> None:
  signal = _bar(
    0,
    high=30.0,
    low=1.0,
    close=10.5,
    adjustment_factor=3.0,
  )
  history = _signal_history(signal)

  metrics = calculate_consolidation_metrics(signal, history)

  assert metrics is not None
  assert metrics.range_ratio == pytest.approx(0.02)
  assert metrics.slope_per_day == pytest.approx(0.0)
  assert metrics.atr_ratio == pytest.approx(0.02)
  assert metrics.volume_ratio_5_to_20 == pytest.approx(100.0 / 115.0)


@pytest.mark.parametrize(
  "metrics",
  [
    ConsolidationMetrics(
      CONSOLIDATION_RANGE_RATIO_THRESHOLD,
      0.0,
      0.02,
      0.8,
    ),
    ConsolidationMetrics(
      0.1,
      CONSOLIDATION_SLOPE_ABS_THRESHOLD,
      0.02,
      0.8,
    ),
    ConsolidationMetrics(
      0.1,
      -CONSOLIDATION_SLOPE_ABS_THRESHOLD,
      0.02,
      0.8,
    ),
    ConsolidationMetrics(
      0.1,
      0.0,
      CONSOLIDATION_ATR_RATIO_THRESHOLD,
      0.8,
    ),
    ConsolidationMetrics(0.1, 0.0, 0.02, 1.0),
  ],
)
def test_consolidation_thresholds_are_strict(metrics: ConsolidationMetrics) -> None:
  assert not is_consolidation_setup(metrics)


def test_main_board_limit_up_uses_half_up_price_rounding() -> None:
  limit_up = _bar(0, high=11.17, close=11.17, pre_close=10.15)
  below_limit = _bar(0, high=11.17, close=11.16, pre_close=10.15)
  non_tick_close = _bar(0, high=11.174, close=11.174, pre_close=10.15)

  assert is_main_board_limit_up(limit_up)
  assert not is_main_board_limit_up(below_limit)
  assert not is_main_board_limit_up(non_tick_close)


def test_candidate_marks_signal_day_limit_up() -> None:
  previous = _bar(-1, close=10.15, volume=100.0)
  signal = _bar(0, high=11.17, close=11.17, pre_close=10.15, volume=300.0)

  candidate = _candidate(previous, (signal,))

  assert candidate is not None
  assert candidate.signal_limit_up


@pytest.mark.parametrize(
  ("age", "expected_phase", "expected_position"),
  [
    (0, TripleVolumePhase.SIGNAL, 0.0),
    (1, TripleVolumePhase.OBSERVING, 0.0),
    (2, TripleVolumePhase.ENTRY_T2, 0.25),
    (3, TripleVolumePhase.ENTRY_T3, 0.5),
    (4, TripleVolumePhase.CONSOLIDATING, 0.5),
  ],
)
def test_candidate_phase_tracks_confirmed_entry_schedule(
  age: int,
  expected_phase: TripleVolumePhase,
  expected_position: float,
) -> None:
  previous = _bar(-1, volume=100.0)
  path = tuple(_bar(offset, low=9.8 + offset * 0.01) for offset in range(age + 1))

  candidate = _candidate(previous, path)

  assert candidate is not None
  assert candidate.phase == expected_phase
  assert candidate.base_position_ratio == expected_position


def test_candidate_is_removed_after_breaking_signal_low() -> None:
  previous = _bar(-1, volume=100.0)
  path = (_bar(0, low=9.8), _bar(1, low=9.79))

  assert _candidate(previous, path) is None


def test_candidate_is_removed_when_t1_falls_on_more_volume_than_signal() -> None:
  previous = _bar(-1, volume=100.0)
  path = (
    _bar(0, volume=300.0),
    _bar(1, open=10.4, close=10.1, volume=301.0),
  )

  assert _candidate(previous, path) is None


@pytest.mark.parametrize(
  "t1",
  [
    _bar(1, open=10.4, close=10.1, volume=300.0),
    _bar(1, open=10.1, close=10.4, volume=301.0),
  ],
)
def test_candidate_keeps_t1_when_only_one_rejection_condition_matches(
  t1: TripleVolumeBar,
) -> None:
  previous = _bar(-1, volume=100.0)

  candidate = _candidate(previous, (_bar(0, volume=300.0), t1))

  assert candidate is not None


@pytest.mark.parametrize("stock_code", ["300001.SZ", "301001.SZ", "688001.SH", "689001.SH", "920001.BJ"])
def test_candidate_excludes_growth_star_and_beijing_boards(stock_code: str) -> None:
  previous = _bar(-1, volume=100.0)

  assert _candidate(previous, (_bar(0),), stock_code) is None


def test_adjusted_support_ignores_mechanical_ex_dividend_price_drop() -> None:
  previous = _bar(-1, volume=100.0, adjustment_factor=0.9)
  path = (
    _bar(0, low=9.8, close=10.5, adjustment_factor=0.9),
    _bar(1, low=8.9, close=9.5, adjustment_factor=1.0),
  )

  candidate = _candidate(previous, path)

  assert candidate is not None
  assert candidate.support_distance == pytest.approx(9.5 / (9.8 * 0.9) - 1)


def test_latest_breakout_with_higher_volume_is_right_side_confirmation() -> None:
  previous = _bar(-1, volume=100.0)
  path = (
    _bar(0, high=10.8, volume=300.0),
    _bar(1, high=10.7, close=10.6, volume=180.0),
    _bar(2, high=10.75, close=10.7, volume=170.0),
    _bar(3, high=10.76, close=10.7, volume=160.0),
    _bar(4, high=11.2, close=11.0, volume=220.0),
  )

  candidate = _candidate(previous, path)

  assert candidate is not None
  assert candidate.phase == TripleVolumePhase.RIGHT_SIDE
