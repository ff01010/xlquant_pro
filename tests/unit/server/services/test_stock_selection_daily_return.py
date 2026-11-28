from datetime import date

import pytest

from src.server.services.stock_selection_event_study import (
  D1_STOP_POLICY_VERSION,
  OutcomeBar,
  current_position_valuation,
  evaluate_d1_stop,
  settle_outcomes,
)
from src.server.services.stock_selection_review_service import StockSelectionReviewService


def test_current_position_valuation_uses_latest_close_before_fixed_horizon() -> None:
  entry_date = date(2026, 9, 8)
  valuation_date = date(2026, 9, 9)
  stock = (
    OutcomeBar(entry_date, 10.0, 11.0, 9.0, 10.5),
    OutcomeBar(valuation_date, 10.6, 12.5, 10.2, 12.0),
  )
  benchmark = (
    OutcomeBar(entry_date, 100.0, 102.0, 99.0, 101.0),
    OutcomeBar(valuation_date, 101.0, 103.0, 100.0, 102.0),
  )

  valuation = current_position_valuation(stock, benchmark, valuation_date)

  assert valuation.status == "available"
  assert valuation.valuation_date == valuation_date
  assert valuation.holding_days == 2
  assert valuation.close_price == 12.0
  assert valuation.gross_return == pytest.approx(0.2)
  assert valuation.benchmark_return == pytest.approx(0.02)


@pytest.mark.asyncio
async def test_review_refreshes_daily_net_return_while_outcomes_are_pending() -> None:
  entry_date = date(2026, 9, 8)
  valuation_date = date(2026, 9, 9)
  repository = _DailyReturnRepository(
    entries=[{
      "entry_id": "entry-1",
      "stock_code": "000001.SZ",
      "entry_date": entry_date,
      "entry_price": "10.000000",
      "entry_cost_rate": "0.00080000",
      "exit_cost_rate": "0.00130000",
    }],
    stock=(
      OutcomeBar(entry_date, 10.0, 10.8, 9.8, 10.5),
      OutcomeBar(valuation_date, 10.6, 12.2, 10.4, 12.0),
    ),
    benchmark=(
      OutcomeBar(entry_date, 100.0, 102.0, 99.0, 101.0),
      OutcomeBar(valuation_date, 101.0, 103.0, 100.0, 102.0),
    ),
  )
  service = StockSelectionReviewService(repository)

  refreshed = await service._refresh_daily_returns(valuation_date)

  assert refreshed == 1
  assert len(repository.saved) == 2
  saved = repository.saved[-1]
  expected_net_return = (12.0 * (1 - 0.0013)) / (10.0 * (1 + 0.0008)) - 1
  assert saved["net_return"] == pytest.approx(expected_net_return)
  assert saved["excess_return"] == pytest.approx(expected_net_return - 0.02)
  assert saved["valuation"].holding_days == 2


@pytest.mark.asyncio
async def test_waiting_candidate_does_not_create_a_simulated_entry() -> None:
  service = StockSelectionReviewService(_EntryRowsRepository())
  features = [{
    "stock_code": "002827.SZ",
    "baseline_candidate": True,
    "signal_status": "WAIT",
    "total_score": 88.0,
  }]

  rows = await service._entry_rows("run-1", date(2026, 9, 7), features)

  assert rows == []


@pytest.mark.asyncio
async def test_confirmed_signal_enters_at_same_day_close() -> None:
  entry_rule = "breakout_same_close"
  service = StockSelectionReviewService(_EntryRowsRepository())
  features = [{
    "stock_code": "002827.SZ",
    "baseline_candidate": True,
    "signal_status": "BREAKOUT",
    "total_score": 88.0,
  }]

  rows = await service._entry_rows("run-1", date(2026, 9, 7), features)

  assert len(rows) == 1
  assert rows[0][2] == entry_rule
  assert rows[0][4] == date(2026, 9, 7)
  assert rows[0][5] == "same_close"
  assert rows[0][7]["entry_rules"] == [entry_rule]
  assert rows[0][7]["signal_events"] == [{
    "trigger_date": "2026-09-07",
    "entry_rules": [entry_rule],
    "signal_status": "BREAKOUT",
    "total_score": 88.0,
  }]


@pytest.mark.asyncio
async def test_pullback_candidate_does_not_create_a_simulated_entry() -> None:
  service = StockSelectionReviewService(_EntryRowsRepository())
  features = [{
    "stock_code": "002827.SZ",
    "baseline_candidate": True,
    "signal_status": "PULLBACK",
    "total_score": 88.0,
  }]

  rows = await service._entry_rows("run-1", date(2026, 9, 7), features)

  assert rows == []


def test_same_close_position_valuation_starts_d1_on_next_session() -> None:
  entry_date = date(2026, 9, 8)
  valuation_date = date(2026, 9, 9)
  stock = (
    OutcomeBar(entry_date, 10.0, 11.0, 9.0, 10.5),
    OutcomeBar(valuation_date, 10.6, 12.5, 10.2, 12.0),
  )
  benchmark = (
    OutcomeBar(entry_date, 100.0, 102.0, 99.0, 101.0),
    OutcomeBar(valuation_date, 101.0, 103.0, 100.0, 102.0),
  )

  valuation = current_position_valuation(
    stock,
    benchmark,
    valuation_date,
    entry_price=10.5,
    entry_price_basis="same_close",
  )

  assert valuation.holding_days == 1
  assert valuation.gross_return == pytest.approx(12.0 / 10.5 - 1)
  assert valuation.benchmark_return == pytest.approx(102.0 / 101.0 - 1)
  assert valuation.mfe == pytest.approx(12.5 / 10.5 - 1)


def test_same_close_d20_settlement_uses_twentieth_following_session() -> None:
  dates = [date(2026, 8, 3 + offset) for offset in range(21)]
  stock = tuple(
    OutcomeBar(day, 10.0, 11.0, 9.0, 10.0 + index / 10)
    for index, day in enumerate(dates)
  )
  benchmark = tuple(
    OutcomeBar(day, 100.0, 102.0, 99.0, 100.0 + index)
    for index, day in enumerate(dates)
  )

  outcomes = settle_outcomes(
    stock,
    benchmark,
    entry_price=10.0,
    entry_price_basis="same_close",
  )
  outcome = next(item for item in outcomes if item.horizon_days == 20)

  assert outcome.status == "completed"
  assert outcome.entry_date == dates[0]
  assert outcome.exit_date == dates[20]
  assert outcome.stock_return == pytest.approx(0.2)
  assert outcome.benchmark_return == pytest.approx(0.2)


def test_same_close_d3_settlement_uses_third_following_session() -> None:
  dates = [date(2026, 8, 3 + offset) for offset in range(4)]
  stock = tuple(
    OutcomeBar(day, 10.0, 11.0, 9.0, 10.0 + index)
    for index, day in enumerate(dates)
  )
  benchmark = tuple(
    OutcomeBar(day, 100.0, 102.0, 99.0, 100.0 + index)
    for index, day in enumerate(dates)
  )

  outcomes = settle_outcomes(
    stock,
    benchmark,
    entry_price=10.0,
    entry_price_basis="same_close",
  )
  outcome = next(item for item in outcomes if item.horizon_days == 3)

  assert outcome.status == "completed"
  assert outcome.exit_date == dates[3]
  assert outcome.stock_return == pytest.approx(0.3)


def test_same_close_d1_touch_stop_closes_every_horizon() -> None:
  entry_date = date(2026, 9, 8)
  d1_date = date(2026, 9, 9)
  stock = (
    OutcomeBar(entry_date, 10.0, 10.2, 9.9, 10.0),
    OutcomeBar(d1_date, 10.0, 10.1, 9.7, 9.9),
  )
  benchmark = (
    OutcomeBar(entry_date, 100.0, 101.0, 99.0, 100.0),
    OutcomeBar(d1_date, 100.0, 102.0, 99.0, 101.0),
  )

  outcomes = settle_outcomes(
    stock,
    benchmark,
    entry_price=10.0,
    entry_price_basis="same_close",
    d1_stop_loss=0.02,
  )

  assert {outcome.exit_date for outcome in outcomes} == {d1_date}
  assert all(outcome.exit_price == pytest.approx(9.8) for outcome in outcomes)
  assert {outcome.exit_reason for outcome in outcomes} == {"d1_touch_stop"}


def test_same_close_d1_gap_stop_uses_open_price() -> None:
  entry_date = date(2026, 9, 8)
  d1_date = date(2026, 9, 9)
  stock = (
    OutcomeBar(entry_date, 10.0, 10.2, 9.9, 10.0),
    OutcomeBar(d1_date, 9.5, 9.7, 9.4, 9.6),
  )
  benchmark = (
    OutcomeBar(entry_date, 100.0, 101.0, 99.0, 100.0),
    OutcomeBar(d1_date, 100.0, 102.0, 99.0, 101.0),
  )

  outcome = settle_outcomes(
    stock,
    benchmark,
    entry_price=10.0,
    entry_price_basis="same_close",
    d1_stop_loss=0.02,
  )[0]

  assert outcome.exit_price == 9.5
  assert outcome.exit_reason == "d1_gap_stop"


def test_same_close_stop_ignores_a_first_breach_on_d2() -> None:
  dates = [date(2026, 9, 8 + offset) for offset in range(4)]
  stock = (
    OutcomeBar(dates[0], 10.0, 10.2, 9.9, 10.0),
    OutcomeBar(dates[1], 10.0, 10.2, 9.9, 10.1),
    OutcomeBar(dates[2], 9.7, 9.8, 9.5, 9.6),
    OutcomeBar(dates[3], 10.0, 10.4, 9.9, 10.3),
  )
  benchmark = tuple(
    OutcomeBar(day, 100.0, 102.0, 99.0, 100.0)
    for day in dates
  )

  outcome = settle_outcomes(
    stock,
    benchmark,
    entry_price=10.0,
    entry_price_basis="same_close",
    d1_stop_loss=0.02,
  )[0]

  assert outcome.exit_date == dates[3]
  assert outcome.exit_price == 10.3
  assert outcome.exit_reason == "fixed_horizon"


@pytest.mark.parametrize("d1_bar", [
  None,
  OutcomeBar(date(2026, 9, 9), 10.0, 10.0, 10.0, 10.0, True),
])
def test_d1_stop_does_not_defer_when_d1_is_unavailable(
  d1_bar: OutcomeBar | None,
) -> None:
  entry_date = date(2026, 9, 8)
  d1_date = date(2026, 9, 9)
  stock = [OutcomeBar(entry_date, 10.0, 10.2, 9.9, 10.0)]
  if d1_bar is not None:
    stock.append(d1_bar)
  benchmark = (
    OutcomeBar(entry_date, 100.0, 101.0, 99.0, 100.0),
    OutcomeBar(d1_date, 100.0, 102.0, 99.0, 101.0),
  )

  decision = evaluate_d1_stop(stock, benchmark, 10.0)

  assert decision.status == "clear"


@pytest.mark.asyncio
async def test_review_reconciles_existing_d1_stop_and_terminal_return() -> None:
  entry_date = date(2026, 9, 8)
  d1_date = date(2026, 9, 9)
  repository = _D1StopRepository(
    entry={
      "entry_id": "entry-1",
      "stock_code": "000001.SZ",
      "entry_date": entry_date,
      "entry_price": "10.000000",
      "entry_cost_rate": "0.00080000",
      "exit_cost_rate": "0.00130000",
    },
    stock=(
      OutcomeBar(entry_date, 10.0, 10.2, 9.9, 10.0),
      OutcomeBar(d1_date, 10.0, 10.1, 9.7, 9.9),
    ),
    benchmark=(
      OutcomeBar(entry_date, 100.0, 101.0, 99.0, 100.0),
      OutcomeBar(d1_date, 100.0, 102.0, 99.0, 101.0),
    ),
  )

  settled = await StockSelectionReviewService(repository).reconcile_d1_stops(d1_date)

  assert settled == 4
  assert len(repository.outcomes) == 4
  assert all(item[3] for item in repository.outcomes)
  assert repository.marked_policy == D1_STOP_POLICY_VERSION
  assert repository.deleted_after == d1_date
  assert repository.saved[0]["valuation"].close_price == pytest.approx(9.8)


class _DailyReturnRepository:
  def __init__(
    self,
    entries: list[dict[str, object]],
    stock: tuple[OutcomeBar, ...],
    benchmark: tuple[OutcomeBar, ...],
  ) -> None:
    self.entries = entries
    self.stock = stock
    self.benchmark = benchmark
    self.saved: list[dict[str, object]] = []

  async def active_simulation_entries(self, as_of: date) -> list[dict[str, object]]:
    return self.entries

  async def simulation_bars(
    self,
    stock_code: str,
    entry_date: date,
    as_of: date,
  ) -> tuple[tuple[OutcomeBar, ...], tuple[OutcomeBar, ...]]:
    return self.stock, self.benchmark

  async def upsert_simulation_daily_return(
    self,
    entry_id: str,
    valuation: object,
    net_return: float | None,
    excess_return: float | None,
  ) -> None:
    self.saved.append({
      "entry_id": entry_id,
      "valuation": valuation,
      "net_return": net_return,
      "excess_return": excess_return,
    })


class _EntryRowsRepository:
  pass


class _D1StopRepository:
  def __init__(
    self,
    entry: dict[str, object],
    stock: tuple[OutcomeBar, ...],
    benchmark: tuple[OutcomeBar, ...],
  ) -> None:
    self.entry = entry
    self.stock = stock
    self.benchmark = benchmark
    self.outcomes: list[tuple[str, object, float | None, bool]] = []
    self.saved: list[dict[str, object]] = []
    self.marked_policy: str | None = None
    self.deleted_after: date | None = None

  async def simulation_entries_needing_exit_policy(
    self, as_of: date, policy_version: str, strategy_version: str,
  ) -> list[dict[str, object]]:
    return [self.entry]

  async def simulation_bars(
    self, stock_code: str, entry_date: date, as_of: date,
  ) -> tuple[tuple[OutcomeBar, ...], tuple[OutcomeBar, ...]]:
    return self.stock, self.benchmark

  async def upsert_simulation_outcome(
    self,
    entry_id: str,
    outcome: object,
    net_return: float | None,
    replace: bool = False,
  ) -> None:
    self.outcomes.append((entry_id, outcome, net_return, replace))

  async def mark_simulation_exit_policy(
    self, entry_id: str, policy_version: str,
  ) -> None:
    self.marked_policy = policy_version

  async def delete_simulation_daily_returns_after(
    self, entry_id: str, exit_date: date,
  ) -> None:
    self.deleted_after = exit_date

  async def upsert_simulation_daily_return(
    self,
    entry_id: str,
    valuation: object,
    net_return: float | None,
    excess_return: float | None,
  ) -> None:
    self.saved.append({
      "entry_id": entry_id,
      "valuation": valuation,
      "net_return": net_return,
      "excess_return": excess_return,
    })
