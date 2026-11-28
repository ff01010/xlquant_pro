from datetime import date

import pytest

from src.server.services.stock_selection_review_service import (
  StockSelectionReviewService,
  _entry_execution_context,
  _entry_price,
  _entry_rejection,
)


def _entry(**overrides: object) -> dict[str, object]:
  entry: dict[str, object] = {
    "planned_entry_date": date(2026, 9, 8),
    "open": "10.20",
    "high": "10.80",
    "low": "10.10",
    "close": "10.70",
    "pre_close": "10.00",
    "volume": "1000000",
    "amount": "10500000",
    "board": "主板",
    "is_st": False,
    "risk_warning_statuses": [],
    "is_suspended": False,
  }
  entry.update(overrides)
  return entry


def test_plain_st_is_unavailable_for_entry() -> None:
  entry = _entry(is_st=True, risk_warning_statuses=["ST"])

  assert _entry_rejection(entry) == "ST"


def test_star_st_does_not_make_a_tradeable_open_unavailable() -> None:
  entry = _entry(is_st=False, risk_warning_statuses=["*ST"])

  assert _entry_rejection(entry) is None


def test_close_at_limit_does_not_reject_a_tradeable_open() -> None:
  entry = _entry(open="10.20", close="11.00", high="11.00")

  assert _entry_rejection(entry) is None


def test_open_at_limit_is_unavailable_for_next_open_entry() -> None:
  entry = _entry(open="11.00", high="11.00", close="10.80")

  assert _entry_rejection(entry) == "涨停不可成交"


def test_breakout_close_at_limit_uses_simulated_close_fill() -> None:
  entry = _entry(
    entry_rule="breakout_same_close",
    entry_price_basis="same_close",
    open="10.20",
    close="11.00",
    high="11.00",
  )

  assert _entry_rejection(entry) is None
  assert _entry_price(entry) == 11.0
  assert _entry_execution_context(entry) == {
    "entry_fill_mode": "limit_up_close_simulation",
  }


def test_non_breakout_close_at_limit_remains_unavailable() -> None:
  entry = _entry(
    entry_rule="pullback_same_close",
    entry_price_basis="same_close",
    open="10.20",
    close="11.00",
    high="11.00",
  )

  assert _entry_rejection(entry) == "涨停不可成交"


def test_same_close_entry_uses_close_even_when_open_is_at_limit() -> None:
  entry = _entry(
    entry_price_basis="same_close",
    open="11.00",
    high="11.00",
    close="10.80",
  )

  assert _entry_rejection(entry) is None
  assert _entry_price(entry) == 10.8


def test_main_board_risk_warning_limit_changed_on_2026_07_06() -> None:
  before_change = _entry(
    planned_entry_date=date(2026, 7, 3),
    open="10.50",
    high="10.50",
    close="10.40",
    is_st=True,
    risk_warning_statuses=["*ST"],
  )
  after_change = _entry(
    planned_entry_date=date(2026, 7, 6),
    open="10.50",
    high="10.60",
    close="10.40",
    is_st=True,
    risk_warning_statuses=["*ST"],
  )

  assert _entry_rejection(before_change) == "涨停不可成交"
  assert _entry_rejection(after_change) is None


@pytest.mark.asyncio
async def test_review_marks_limit_up_close_as_simulated_entry() -> None:
  repository = _EntryRepository(_entry(
    entry_id="entry-1",
    entry_rule="breakout_same_close",
    entry_price_basis="same_close",
    open="10.20",
    close="11.00",
    high="11.00",
  ))

  entered = await StockSelectionReviewService(repository)._enter_due(
    date(2026, 9, 8),
  )

  assert entered == 1
  assert repository.saved == (
    "entry-1",
    "entered",
    None,
    date(2026, 9, 8),
    11.0,
    {"entry_fill_mode": "limit_up_close_simulation"},
  )


class _EntryRepository:
  def __init__(self, entry: dict[str, object]) -> None:
    self.entry = entry
    self.saved: tuple[object, ...] | None = None

  async def simulation_entries_due(
    self, as_of: date,
  ) -> list[dict[str, object]]:
    return [self.entry]

  async def mark_simulation_entry(
    self,
    entry_id: str,
    status: str,
    reason: str | None,
    entry_date: date | None = None,
    entry_price: float | None = None,
    execution_context: dict[str, str] | None = None,
  ) -> None:
    self.saved = (
      entry_id, status, reason, entry_date, entry_price, execution_context,
    )
