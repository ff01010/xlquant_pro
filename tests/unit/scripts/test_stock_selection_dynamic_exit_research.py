from datetime import date, timedelta

import pandas as pd
import pytest

from scripts.run_stock_selection_dynamic_exit_research import (
  BASELINE,
  ExitVariant,
  run_dynamic_exit_backtest,
)


def _calendar(days: int = 21) -> list[date]:
  start = date(2026, 1, 5)
  return [start + timedelta(days=offset) for offset in range(days)]


def _prices(calendar: list[date]) -> pd.DataFrame:
  return pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "trade_date": trade_date,
      "open": 10.0,
      "high": 10.2,
      "low": 9.8,
      "close": 10.0,
      "pre_close": 10.0,
      "is_suspended": False,
      "is_st": False,
      "board": "主板",
      "cumulative_dr": 1.0,
    }
    for trade_date in calendar
  ])


def _benchmark(calendar: list[date]) -> pd.DataFrame:
  return pd.DataFrame([
    {"trade_date": trade_date, "open": 100.0, "close": 100.0}
    for trade_date in calendar
  ]).set_index("trade_date")


def _signals(calendar: list[date], offsets: tuple[int, ...] = (0,)) -> pd.DataFrame:
  return pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[offset],
      "signal_status": "WAIT",
      "breakout_level": None,
    }
    for offset in offsets
  ])


def test_hard_stop_exits_at_threshold_and_charges_costs() -> None:
  calendar = _calendar()
  prices = _prices(calendar)
  prices.loc[prices["trade_date"] == calendar[1], "low"] = 9.30
  variant = ExitVariant("sl_6", hard_stop=0.06)

  result = run_dynamic_exit_backtest(
    _signals(calendar), prices, _benchmark(calendar), calendar, (variant,)
  )[0]

  expected = 9.40 * (1 - 0.0013) / (10.0 * (1 + 0.0008)) - 1
  assert result.exit_reason == "hard_stop"
  assert result.holding_days == 1
  assert result.net_return == pytest.approx(expected)


def test_gap_below_stop_uses_open_price() -> None:
  calendar = _calendar()
  prices = _prices(calendar)
  gap_day = prices["trade_date"] == calendar[2]
  prices.loc[gap_day, ["open", "high", "low", "close"]] = [
    9.20,
    9.30,
    9.10,
    9.20,
  ]
  prices.loc[gap_day, "pre_close"] = 10.0
  variant = ExitVariant("sl_6", hard_stop=0.06)

  result = run_dynamic_exit_backtest(
    _signals(calendar), prices, _benchmark(calendar), calendar, (variant,)
  )[0]

  assert result.exit_reason == "hard_stop"
  expected = 9.20 * (1 - 0.0013) / (10.0 * (1 + 0.0008)) - 1
  assert result.net_return == pytest.approx(expected)


def test_same_day_stop_and_profit_uses_conservative_stop_first() -> None:
  calendar = _calendar()
  prices = _prices(calendar)
  prices.loc[prices["trade_date"] == calendar[1], ["high", "low"]] = [
    12.0,
    9.0,
  ]
  variant = ExitVariant("bracket", hard_stop=0.06, take_profit=0.12)

  result = run_dynamic_exit_backtest(
    _signals(calendar), prices, _benchmark(calendar), calendar, (variant,)
  )[0]

  assert result.exit_reason == "hard_stop"


def test_trailing_stop_activates_from_prior_day_peak() -> None:
  calendar = _calendar()
  prices = _prices(calendar)
  prices.loc[prices["trade_date"] == calendar[1], ["high", "low", "close"]] = [
    11.30,
    9.90,
    11.00,
  ]
  prices.loc[prices["trade_date"] == calendar[2], ["open", "high", "low", "close"]] = [
    10.90,
    11.10,
    10.60,
    10.80,
  ]
  variant = ExitVariant(
    "trailing",
    hard_stop=0.08,
    trail_activation=0.10,
    trailing_drawdown=0.05,
  )

  result = run_dynamic_exit_backtest(
    _signals(calendar), prices, _benchmark(calendar), calendar, (variant,)
  )[0]

  assert result.exit_reason == "trailing_stop"
  assert result.holding_days == 2
  assert result.net_return > 0


def test_repeated_signals_stay_in_one_twenty_day_cycle() -> None:
  calendar = _calendar(41)

  results = run_dynamic_exit_backtest(
    _signals(calendar, (0, 3, 20)),
    _prices(calendar),
    _benchmark(calendar),
    calendar,
    (BASELINE,),
  )

  assert [result.signal_date for result in results] == [calendar[0], calendar[20]]
  assert all(result.exit_reason == "fixed_d20" for result in results)
