from __future__ import annotations

from datetime import date, timedelta

import pytest

from scripts.run_triple_volume_pullback_research import (
  PullbackVariant,
  _SIGNAL_PATH_SQL,
  _find_entry,
  _simulate,
)
from scripts.run_triple_volume_research import ResearchBar


def _bars(count: int = 38) -> list[ResearchBar]:
  start = date(2026, 1, 5)
  result = []
  for position in range(count):
    result.append(ResearchBar(
      position=position,
      trade_date=start + timedelta(days=position),
      open=10.2,
      high=10.5,
      low=10.1,
      close=10.3,
      pre_close=10.0,
      volume=300.0,
      factor=1.0,
      suspended=False,
      is_st=False,
      tradeable=True,
      board="主板",
    ))
  return result


def _benchmark(bars: list[ResearchBar]) -> dict[date, tuple[float, float]]:
  return {bar.trade_date: (bar.open, bar.close) for bar in bars}


def test_signal_uses_previous_day_volume_and_close_above_three_lines() -> None:
  assert "LAG(volume) OVER stock_history AS previous_volume" in _SIGNAL_PATH_SQL
  assert "previous_volume>0" in _SIGNAL_PATH_SQL
  assert "volume>=previous_volume*3" in _SIGNAL_PATH_SQL
  assert "close>pre_close" in _SIGNAL_PATH_SQL
  assert "close*cumulative_dr>GREATEST(ma5,ma10,ma20)" in _SIGNAL_PATH_SQL
  assert "average_volume_5" not in _SIGNAL_PATH_SQL


def test_finds_shrinking_positive_pullback_and_enters_at_close() -> None:
  bars = _bars()
  bars[2] = ResearchBar(**{
    **bars[2].__dict__,
    "open": 10.1,
    "low": 10.1,
    "close": 10.35,
    "volume": 140.0,
  })
  variant = PullbackVariant("test", 5, 0.5)

  entry_position, reason = _find_entry(variant, bars)
  outcome = _simulate(variant, "000001.SZ", bars[0].trade_date, bars, 5, _benchmark(bars))

  assert (entry_position, reason) == (2, "entry_found")
  assert outcome.status == "completed"
  assert outcome.entry_legs[0].price == pytest.approx(bars[2].close)


def test_positive_pullback_uses_previous_close_instead_of_open() -> None:
  bars = _bars()
  bars[2] = ResearchBar(**{
    **bars[2].__dict__,
    "open": 10.4,
    "low": 10.1,
    "close": 10.35,
    "pre_close": 10.3,
    "volume": 140.0,
  })

  entry_position, reason = _find_entry(PullbackVariant("test", 5, 0.5), bars)

  assert (entry_position, reason) == (2, "entry_found")


def test_rejects_pullback_that_is_not_contracting() -> None:
  bars = _bars()
  bars[2] = ResearchBar(**{
    **bars[2].__dict__,
    "open": 10.1,
    "low": 10.1,
    "close": 10.35,
    "volume": 180.0,
  })

  position, reason = _find_entry(PullbackVariant("test", 5, 0.5), bars)

  assert position is None
  assert reason == "no_valid_pullback_b_point"


def test_close_below_signal_close_invalidates_before_entry() -> None:
  bars = _bars()
  bars[1] = ResearchBar(**{**bars[1].__dict__, "close": 10.2})
  bars[0] = ResearchBar(**{**bars[0].__dict__, "close": 10.3})

  position, reason = _find_entry(PullbackVariant("test", 5, 0.5), bars)

  assert position is None
  assert reason == "signal_close_broken_before_entry"


def test_stop_uses_next_open_after_close_break() -> None:
  bars = _bars()
  bars[1] = ResearchBar(**{
    **bars[1].__dict__,
    "open": 10.1,
    "low": 10.1,
    "close": 10.35,
    "volume": 140.0,
  })
  bars[3] = ResearchBar(**{**bars[3].__dict__, "close": 9.9})
  bars[4] = ResearchBar(**{**bars[4].__dict__, "open": 9.8})

  outcome = _simulate(
    PullbackVariant("test", 5, 0.5),
    "000001.SZ",
    bars[0].trade_date,
    bars,
    5,
    _benchmark(bars),
  )

  assert outcome.status == "completed"
  assert outcome.exit_reason == "signal_close_stop"
  assert outcome.exit_date == bars[4].trade_date
