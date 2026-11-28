from __future__ import annotations

from datetime import date, timedelta

import pytest

from scripts.run_triple_volume_research import (
  ResearchBar,
  ResearchVariant,
  _planned_entries,
  _simulate,
)


def _bars(count: int = 32) -> list[ResearchBar]:
  start = date(2026, 1, 5)
  result = []
  previous_close = 10.0
  for position in range(count):
    close = 10.4 + position * 0.02
    result.append(ResearchBar(
      position=position,
      trade_date=start + timedelta(days=position),
      open=close - 0.05,
      high=close + 0.10,
      low=9.9,
      close=close,
      pre_close=previous_close,
      volume=300.0 - position,
      factor=1.0,
      suspended=False,
      is_st=False,
      tradeable=True,
      board="主板",
    ))
    previous_close = close
  return result


def _benchmark(bars: list[ResearchBar]) -> dict[date, tuple[float, float]]:
  return {bar.trade_date: (bar.open, bar.close) for bar in bars}


def test_base_variant_builds_only_the_confirmed_half_position() -> None:
  bars = _bars()
  variant = ResearchVariant("base")

  outcome = _simulate(variant, "000001.SZ", bars[0].trade_date, bars, 5, _benchmark(bars))

  assert outcome.status == "completed"
  assert outcome.invested_ratio == pytest.approx(0.5)
  assert [entry.reason for entry in outcome.entry_legs] == ["T+2", "T+3"]


@pytest.mark.parametrize(
  ("base_entries", "expected_positions", "expected_weights", "expected_price_fields"),
  [
    (((1, 0.5),), [1], [0.5], ["close"]),
    (((1, 0.25), (2, 0.25)), [1, 2], [0.25, 0.25], ["close", "open"]),
    (((1, 0.25), (3, 0.25)), [1, 3], [0.25, 0.25], ["close", "open"]),
    (((2, 0.5),), [2], [0.5], ["open"]),
    (((3, 0.5),), [3], [0.5], ["open"]),
  ],
)
def test_entry_timing_variants_keep_total_half_position(
  base_entries: tuple[tuple[int, float], ...],
  expected_positions: list[int],
  expected_weights: list[float],
  expected_price_fields: list[str],
) -> None:
  entries = _planned_entries(ResearchVariant("timing", base_entries=base_entries), _bars())

  assert [entry.position for entry in entries] == expected_positions
  assert [entry.weight for entry in entries] == expected_weights
  assert [entry.price_field for entry in entries] == expected_price_fields
  assert sum(entry.weight for entry in entries) == pytest.approx(0.5)


def test_t1_entry_uses_that_days_close() -> None:
  bars = _bars()

  outcome = _simulate(
    ResearchVariant("t1_close", base_entries=((1, 0.5),)),
    "000001.SZ",
    bars[0].trade_date,
    bars,
    5,
    _benchmark(bars),
  )

  assert outcome.status == "completed"
  assert outcome.entry_legs[0].price == pytest.approx(bars[1].close)


def test_support_break_before_t2_invalidates_the_setup() -> None:
  bars = _bars()
  bars[1] = ResearchBar(**{**bars[1].__dict__, "low": 9.89})

  outcome = _simulate(
    ResearchVariant("base"), "000001.SZ", bars[0].trade_date,
    bars, 5, _benchmark(bars),
  )

  assert outcome.status == "skipped"
  assert outcome.unavailable_reason == "signal_low_broken_before_entry"


def test_t1_bearish_expansion_rejects_later_entry_schedule() -> None:
  bars = _bars()
  bars[1] = ResearchBar(**{
    **bars[1].__dict__,
    "open": bars[1].close + 0.1,
    "close": bars[1].close - 0.1,
    "volume": bars[0].volume + 1,
  })

  outcome = _simulate(
    ResearchVariant("base"),
    "000001.SZ",
    bars[0].trade_date,
    bars,
    5,
    _benchmark(bars),
  )

  assert outcome.status == "skipped"
  assert outcome.unavailable_reason == "t1_bearish_expansion"


def test_t1_entry_does_not_use_same_day_close_as_lookahead_filter() -> None:
  bars = _bars()
  bars[1] = ResearchBar(**{
    **bars[1].__dict__,
    "open": bars[1].close + 0.1,
    "close": bars[1].close - 0.1,
    "volume": bars[0].volume + 1,
  })

  outcome = _simulate(
    ResearchVariant("t1", base_entries=((1, 0.5),)),
    "000001.SZ",
    bars[0].trade_date,
    bars,
    5,
    _benchmark(bars),
  )

  assert outcome.unavailable_reason != "t1_bearish_expansion"


def test_right_side_confirmation_uses_the_remaining_half_position_next_open() -> None:
  bars = _bars()
  bars[4] = ResearchBar(**{
    **bars[4].__dict__,
    "high": 11.2,
    "close": 11.1,
    "volume": bars[3].volume * 1.3,
  })
  variant = ResearchVariant(
    "right_side",
    right_side_volume_ratio=1.2,
    right_side_max_age=5,
  )

  outcome = _simulate(variant, "000001.SZ", bars[0].trade_date, bars, 5, _benchmark(bars))

  assert outcome.status == "completed"
  assert outcome.invested_ratio == pytest.approx(1.0)
  assert outcome.entry_legs[-1].position == 5
  assert outcome.entry_legs[-1].reason == "right_side_T+4"
