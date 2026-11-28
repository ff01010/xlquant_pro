from dataclasses import replace
from datetime import date, timedelta

import pytest

from scripts.run_stock_selection_two_percent_stop_research import (
  CompletedOutcome,
  DailyBar,
  evaluate_stop,
  summarize,
)


def _calendar() -> list[date]:
  start = date(2026, 1, 5)
  return [start + timedelta(days=offset) for offset in range(21)]


def _outcome(horizon: int = 5, baseline_return: float = 0.05) -> CompletedOutcome:
  calendar = _calendar()
  return CompletedOutcome(
    entry_id="entry-1",
    stock_code="000001.SZ",
    stock_name="测试股份",
    entry_date=calendar[0],
    entry_price=10.0,
    entry_cost_rate=0.0008,
    exit_cost_rate=0.0013,
    horizon_days=horizon,
    baseline_exit_date=calendar[horizon],
    baseline_net_return=baseline_return,
  )


def _bar(
  trade_date: date,
  open_price: float = 10.0,
  low: float = 9.9,
  suspended: bool = False,
) -> DailyBar:
  return DailyBar(
    trade_date=trade_date,
    open=open_price,
    high=max(open_price, 10.1),
    low=low,
    close=open_price,
    is_suspended=suspended,
  )


def test_touch_stop_only_checks_first_session_after_same_close_entry() -> None:
  calendar = _calendar()
  bars = {
    calendar[0]: _bar(calendar[0], low=9.0),
    calendar[1]: _bar(calendar[1], low=9.70),
  }

  result = evaluate_stop(_outcome(), calendar, bars)

  expected = 9.80 * (1 - 0.0013) / (10.0 * (1 + 0.0008)) - 1
  assert result.exit_reason == "d1_touch_stop"
  assert result.stop_exit_date == calendar[1]
  assert result.holding_days == 1
  assert result.stop_net_return == pytest.approx(expected)


def test_gap_below_stop_exits_at_open() -> None:
  calendar = _calendar()
  bars = {calendar[1]: _bar(calendar[1], open_price=9.50, low=9.40)}

  result = evaluate_stop(_outcome(), calendar, bars)

  expected = 9.50 * (1 - 0.0013) / (10.0 * (1 + 0.0008)) - 1
  assert result.exit_reason == "d1_gap_stop"
  assert result.stop_exit_price == 9.50
  assert result.stop_net_return == pytest.approx(expected)


def test_suspended_d1_does_not_defer_stop_to_d2() -> None:
  calendar = _calendar()
  bars = {
    calendar[1]: _bar(calendar[1], open_price=0.0, low=0.0, suspended=True),
    calendar[2]: _bar(calendar[2], low=9.70),
  }

  result = evaluate_stop(_outcome(), calendar, bars)

  assert result.exit_reason == "fixed_horizon"
  assert result.stop_exit_date == calendar[5]
  assert result.holding_days == 5


def test_d2_breach_is_ignored_after_d1_holds() -> None:
  calendar = _calendar()
  bars = {
    calendar[1]: _bar(calendar[1], low=9.90),
    calendar[2]: _bar(calendar[2], low=9.00),
  }

  result = evaluate_stop(_outcome(), calendar, bars)

  assert result.exit_reason == "fixed_horizon"
  assert result.stop_net_return == 0.05


def test_no_stop_preserves_matched_baseline_return() -> None:
  calendar = _calendar()
  bars = {
    trade_date: _bar(trade_date)
    for trade_date in calendar[1:6]
  }

  result = evaluate_stop(_outcome(baseline_return=0.072), calendar, bars)

  assert result.exit_reason == "fixed_horizon"
  assert result.stop_net_return == 0.072
  assert result.return_delta == 0.0


def test_summary_compares_same_outcomes_by_horizon() -> None:
  calendar = _calendar()
  stopped = evaluate_stop(
    _outcome(baseline_return=-0.08),
    calendar,
    {calendar[1]: _bar(calendar[1], low=9.70)},
  )
  held = evaluate_stop(
    replace(_outcome(baseline_return=0.10), entry_id="entry-2"),
    calendar,
    {trade_date: _bar(trade_date) for trade_date in calendar[1:6]},
  )

  summary = summarize([stopped, held])[0]

  assert summary["sample_count"] == 2
  assert summary["stop_count"] == 1
  assert summary["stop_rate"] == 0.5
  assert summary["improved_count"] == 1
  assert summary["unchanged_count"] == 1
  assert summary["stop_mean_net_return"] > summary["baseline_mean_net_return"]
