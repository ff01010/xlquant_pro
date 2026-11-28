from datetime import date
from unittest.mock import AsyncMock

import pytest

from src.server.services.stock_selection_event_study import EventOutcome, HORIZONS
from src.server.services.stock_selection_repository import StockSelectionRepository


def test_supported_horizons_replace_forty_days_with_three_days() -> None:
  assert HORIZONS == (3, 5, 10, 20)


@pytest.mark.asyncio
async def test_event_outcome_history_returns_total_without_leaking_window_column() -> None:
  repository = StockSelectionRepository()
  repository._fetchall = AsyncMock(return_value=[{
    "stock_code": "000001.SZ",
    "stock_return": "0.25000000",
    "total_count": 169,
  }])

  rows, total = await repository.event_outcome_history(5, 50, 0)

  assert total == 169
  assert rows == [{"stock_code": "000001.SZ", "stock_return": "0.25000000"}]
  repository._fetchall.assert_awaited_once()
  query = repository._fetchall.await_args.args[0]
  assert "stock_selection_simulated_entry" in query
  assert "outcome.entry_id=entry.entry_id" in query
  assert "outcome.net_return AS stock_return" in query
  assert "entry_fill_mode" in query
  assert "result.signal_status='BREAKOUT'" in query
  assert repository._fetchall.await_args.args[1] == (5, 50, 0)


@pytest.mark.asyncio
async def test_simulated_entries_exclude_completed_selected_horizon() -> None:
  repository = StockSelectionRepository()
  repository._fetchall = AsyncMock(return_value=[])

  await repository.simulated_entries(None, 200, 20)

  query, params = repository._fetchall.await_args.args
  assert "outcome.status IS DISTINCT FROM 'completed'" in query
  assert params == (20, None, None, 200)


@pytest.mark.asyncio
async def test_daily_review_rebases_to_the_latest_strategy_run() -> None:
  repository = StockSelectionRepository()
  repository._fetchall = AsyncMock(side_effect=[
    [],
    [{
      "review_id": "review-1",
      "research_run_id": "research-1",
      "source_run_id": "old-run",
      "trade_date": date(2026, 10, 12),
    }],
  ])
  repository._write = AsyncMock(return_value=[{
    "review_id": "review-1",
    "research_run_id": "research-1",
    "source_run_id": "new-run",
    "trade_date": date(2026, 10, 12),
  }])

  review = await repository.create_daily_review("new-run", date(2026, 10, 12))

  assert review["source_run_id"] == "new-run"
  query, params = repository._write.await_args.args
  assert "DELETE FROM model.stock_selection_parameter_variant_signal" in query
  assert "DELETE FROM model.stock_selection_research_feature_snapshot" in query
  assert "SET source_run_id=%s,status='running'" in query
  assert params == ("review-1", "new-run", "new-run")


@pytest.mark.asyncio
async def test_settlement_suppresses_followup_action_signals_until_exit() -> None:
  repository = StockSelectionRepository()
  repository._fetchall = AsyncMock(return_value=[
    _signal_row("run-1", date(2026, 9, 1), "BREAKOUT"),
    _signal_row("run-2", date(2026, 9, 2), "BREAKOUT"),
  ])
  repository._calculate_missing_outcomes = AsyncMock(side_effect=[
    _completed_outcomes(date(2026, 9, 30)),
    _completed_outcomes(date(2026, 10, 8)),
  ])
  repository._upsert_event_outcome = AsyncMock()

  changed = await repository.settle_event_outcomes(date(2026, 10, 9))

  assert changed == 8
  statuses = [call.args[3].status for call in repository._upsert_event_outcome.await_args_list]
  assert statuses == ["completed"] * 4 + ["suppressed"] * 4
  query = repository._fetchall.await_args.args[0]
  assert "result.signal_status='BREAKOUT'" in query


@pytest.mark.asyncio
async def test_research_status_aggregates_same_close_simulated_outcomes() -> None:
  repository = StockSelectionRepository()
  repository.latest = AsyncMock(return_value={
    "run_id": "latest-run",
    "trade_date": date(2026, 10, 9),
  })
  repository._fetchall = AsyncMock(side_effect=[
    [{
      "horizon_days": 5,
      "completed_count": 31,
      "pending_count": 9,
      "skipped_count": 0,
      "suppressed_count": 32,
    }],
    [],
  ])

  result = await repository.research_status()

  assert result["正式信号"]["信号日"] == date(2026, 10, 9)
  assert result["正式信号"]["结算进度"][0]["completed_count"] == 31
  query, params = repository._fetchall.await_args_list[0].args
  assert "stock_selection_simulated_entry" in query
  assert "entry.entry_rule='breakout_same_close'" in query
  assert "outcome.run_id=%s" not in query
  assert params == ()


def _signal_row(run_id: str, trade_date: date, signal_status: str) -> dict[str, object]:
  return {
    "run_id": run_id,
    "trade_date": trade_date,
    "stock_code": "000001.SZ",
    "signal_status": signal_status,
    "outcome_horizon_days": None,
  }


def _completed_outcomes(exit_date: date) -> dict[int, EventOutcome]:
  return {
    horizon: EventOutcome(
      horizon_days=horizon,
      status="completed",
      entry_date=date(2026, 9, 2),
      exit_date=exit_date,
      entry_price=10.0,
      exit_price=11.0,
      stock_return=0.1,
      benchmark_return=0.02,
      excess_return=0.08,
      mfe=0.12,
      mae=-0.03,
    )
    for horizon in HORIZONS
  }
