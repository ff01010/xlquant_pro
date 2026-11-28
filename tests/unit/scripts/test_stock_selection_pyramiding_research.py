from datetime import date, timedelta

import pandas as pd
import pytest

from scripts.run_stock_selection_pyramiding_research import (
  BASELINE,
  CONFIRMATION_ADDS,
  ONE_ADD,
  TWO_ADDS,
  run_pyramiding_backtest,
  summarize_results,
)


def _calendar(days: int = 21) -> list[date]:
  start = date(2026, 1, 5)
  return [start + timedelta(days=offset) for offset in range(days)]


def _prices(calendar: list[date]) -> pd.DataFrame:
  return pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "trade_date": day,
      "open": 10.0,
      "high": 12.2,
      "low": 9.8,
      "close": 12.0 if index == 20 else 10.0,
      "pre_close": 10.0,
      "is_suspended": False,
      "is_st": False,
      "board": "主板",
      "cumulative_dr": 1.0,
    }
    for index, day in enumerate(calendar)
  ])


def _benchmark(calendar: list[date]) -> pd.DataFrame:
  return pd.DataFrame(
    [{"trade_date": day, "open": 100.0, "close": 100.0} for day in calendar]
  ).set_index("trade_date")


def test_baseline_opens_once_and_exits_on_the_twentieth_trading_day() -> None:
  calendar = _calendar()
  signals = pd.DataFrame([{
    "stock_code": "000001.SZ",
    "signal_date": calendar[0],
    "signal_status": "WAIT",
    "breakout_level": None,
  }])

  results = run_pyramiding_backtest(
    signals, _prices(calendar), _benchmark(calendar), calendar, (BASELINE,)
  )

  assert len(results) == 1
  result = results[0]
  assert result.entry_date == calendar[1]
  assert result.exit_date == calendar[20]
  assert result.add_count == 0
  assert result.net_return == pytest.approx(0.1974820144)


def test_one_add_uses_the_next_distinct_signal_and_shared_cycle_exit() -> None:
  calendar = _calendar()
  signals = pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[0],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[5],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
  ])
  prices = _prices(calendar)
  prices.loc[prices["trade_date"] == calendar[6], "open"] = 8.0

  result = run_pyramiding_backtest(
    signals, prices, _benchmark(calendar), calendar, (ONE_ADD,)
  )[0]

  assert result.exit_date == calendar[20]
  assert result.add_count == 1
  assert result.deployed_weight == 1.0
  assert result.capital_utilization == pytest.approx(0.875)
  assert result.benchmark_return == 0.0
  assert result.excess_return == pytest.approx(result.net_return)
  assert result.net_return == pytest.approx(0.3471672661)


def test_confirmation_adds_ignore_wait_and_include_breakout_retest() -> None:
  calendar = _calendar()
  signals = pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[0],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[2],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[4],
      "signal_status": "BREAKOUT",
      "breakout_level": 10.0,
    },
  ])
  prices = _prices(calendar)
  prices["low"] = 10.3
  prices.loc[prices["trade_date"] == calendar[6], ["low", "close"]] = [
    10.1,
    10.0,
  ]
  prices.loc[prices["trade_date"] == calendar[5], "open"] = 9.0
  prices.loc[prices["trade_date"] == calendar[7], "open"] = 8.0

  result = run_pyramiding_backtest(
    signals,
    prices,
    _benchmark(calendar),
    calendar,
    (CONFIRMATION_ADDS,),
  )[0]

  assert result.add_entry_dates == (calendar[5], calendar[7])
  assert result.add_count == 2
  assert result.net_return == pytest.approx(0.3055882872)


def test_risk_warning_stock_is_only_skipped_when_open_is_at_price_limit() -> None:
  calendar = _calendar()
  signals = pd.DataFrame([{
    "stock_code": "000001.SZ",
    "signal_date": calendar[0],
    "signal_status": "WAIT",
    "breakout_level": None,
  }])
  prices = _prices(calendar)
  entry_mask = prices["trade_date"] == calendar[1]
  prices.loc[entry_mask, "is_st"] = True
  prices.loc[entry_mask, "open"] = 10.4

  tradeable = run_pyramiding_backtest(
    signals, prices, _benchmark(calendar), calendar, (BASELINE,)
  )

  prices.loc[entry_mask, "open"] = 10.5
  limit_up = run_pyramiding_backtest(
    signals, prices, _benchmark(calendar), calendar, (BASELINE,)
  )
  assert len(tradeable) == 1
  assert limit_up == []


def test_summary_reports_add_frequency_tail_and_fold_consistency() -> None:
  calendar = _calendar()
  signals = pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[0],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
    {
      "stock_code": "000001.SZ",
      "signal_date": calendar[5],
      "signal_status": "WAIT",
      "breakout_level": None,
    },
  ])
  results = run_pyramiding_backtest(
    signals, _prices(calendar), _benchmark(calendar), calendar, (ONE_ADD,)
  )

  summary = summarize_results(results)
  overall = next(item for item in summary if item["window"] == "ALL")

  assert overall["sample_count"] == 1
  assert overall["add_rate"] == 1.0
  assert overall["mean_add_count"] == 1.0
  assert overall["worst_decile_mean"] == pytest.approx(results[0].net_return)
  assert overall["profitable_fold_count"] == 1


def test_same_day_rules_add_once_and_exit_day_signal_starts_new_cycle() -> None:
  calendar = _calendar(41)
  rows = [
    (calendar[0], "WAIT"),
    (calendar[3], "WAIT"),
    (calendar[3], "BREAKOUT"),
    (calendar[20], "WAIT"),
  ]
  signals = pd.DataFrame([
    {
      "stock_code": "000001.SZ",
      "signal_date": signal_date,
      "signal_status": status,
      "breakout_level": None,
    }
    for signal_date, status in rows
  ])

  results = run_pyramiding_backtest(
    signals, _prices(calendar), _benchmark(calendar), calendar, (TWO_ADDS,)
  )

  assert [result.signal_date for result in results] == [calendar[0], calendar[20]]
  assert results[0].add_count == 1
  assert results[1].add_count == 0
