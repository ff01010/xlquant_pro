from datetime import date, timedelta

from src.server.services.stock_selection_watch_service import (
  _candidate_state,
  _hard_failure_reason,
  _is_breakout,
  _short_cycle_metrics,
)


def test_candidate_state_only_promotes_breakout() -> None:
  assert _candidate_state("WAIT") == "WAIT"
  assert _candidate_state("BREAKOUT") == "BREAKOUT"


def test_breakout_uses_platform_high_and_excludes_today() -> None:
  start = date(2026, 1, 1)
  bars = [_bar(start + timedelta(days=index), 10.0, 100.0) for index in range(60)]
  for offset, index in enumerate(range(40, 45)):
    bars[index] = _bar(
      start + timedelta(days=index),
      9.2 + offset * 0.2,
      100.0,
    )
  for index in range(45, 53):
    bars[index]["volume"] = 120.0
  for index in range(53, 60):
    bars[index]["volume"] = 50.0
  bars.append(_bar(start + timedelta(days=60), 10.1, 200.0))

  assert _is_breakout(bars)


def test_st_and_missing_daily_bar_end_watch() -> None:
  target = date(2026, 9, 1)
  bars = [_bar(target, 10.0, 100.0, risk_warning_statuses=("ST",))]

  assert _hard_failure_reason(bars, target) == "ST"
  assert _hard_failure_reason([], target) == "日线缺失"


def test_star_st_does_not_end_watch() -> None:
  target = date(2026, 9, 1)
  bars = [_bar(target, 10.0, 100.0, risk_warning_statuses=("*ST",))]

  assert _hard_failure_reason(bars, target) is None


def test_short_cycle_metrics_keep_continuous_trend_values() -> None:
  start = date(2026, 1, 1)
  bars = [_bar(start + timedelta(days=index), 10 + index * 0.1, 100.0) for index in range(141)]

  metrics = _short_cycle_metrics(bars)

  assert metrics["return20"] is not None and metrics["return20"] > 0
  assert metrics["ma20_slope_5d"] is not None and metrics["ma20_slope_5d"] > 0
  assert metrics["distance_to_high20"] == 1
  assert metrics["atr14_ratio"] is not None


def _bar(
  trade_date: date,
  close: float,
  volume: float,
  risk_warning_statuses: tuple[str, ...] = (),
) -> dict[str, object]:
  return {
    "trade_date": trade_date,
    "open": close,
    "high": close,
    "low": close - 0.1,
    "close": close,
    "pre_close": close,
    "volume": volume,
    "amount": 200_000_000.0,
    "is_suspended": False,
    "risk_warning_statuses": risk_warning_statuses,
    "is_tradeable": True,
  }
