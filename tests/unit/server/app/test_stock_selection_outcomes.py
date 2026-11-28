from typing import Any

import pytest
from fastapi import HTTPException

from src.server.app import stock_selection


class _OutcomeHistoryRepository:
  def __init__(self) -> None:
    self.calls: list[tuple[int, int, int]] = []

  async def event_outcome_history(
    self,
    horizon_days: int,
    limit: int,
    offset: int,
  ) -> tuple[list[dict[str, Any]], int]:
    self.calls.append((horizon_days, limit, offset))
    return [{"stock_code": "000001.SZ", "stock_return": "0.25000000"}], 169


@pytest.mark.asyncio
async def test_event_outcome_history_returns_paginated_completed_records(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  repository = _OutcomeHistoryRepository()
  monkeypatch.setattr(stock_selection, "StockSelectionRepository", lambda: repository)

  result = await stock_selection.event_outcome_history(5, 50, 100)

  assert repository.calls == [(5, 50, 100)]
  assert result["观察期"] == 5
  assert result["历史"][0]["stock_return"] == "0.25000000"
  assert result["总数"] == 169
  assert result["分页"] == {"limit": 50, "offset": 100}
  assert "持仓期间信号不重复入场" in result["口径"]


@pytest.mark.asyncio
async def test_event_outcome_history_supports_three_day_horizon(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  repository = _OutcomeHistoryRepository()
  monkeypatch.setattr(stock_selection, "StockSelectionRepository", lambda: repository)

  result = await stock_selection.event_outcome_history(3, 50, 0)

  assert repository.calls == [(3, 50, 0)]
  assert result["观察期"] == 3


@pytest.mark.asyncio
async def test_event_outcome_history_rejects_unsupported_horizon() -> None:
  with pytest.raises(HTTPException) as error:
    await stock_selection.event_outcome_history(40, 50, 0)

  assert error.value.status_code == 422
