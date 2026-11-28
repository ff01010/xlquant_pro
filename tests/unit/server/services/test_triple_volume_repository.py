from __future__ import annotations

from datetime import date, timedelta
from unittest.mock import AsyncMock

import pytest

from src.server.services.triple_volume_repository import TripleVolumeRepository


def _row(trade_date: date, position: int) -> dict[str, object]:
  is_signal = position == 20
  if is_signal:
    volume = 300.0
  elif position >= 15:
    volume = 100.0
  else:
    volume = 120.0
  return {
    "stock_code": "000001.SZ",
    "stock_name": "平安银行",
    "industry": "银行",
    "trade_date": trade_date,
    "open": 10.0,
    "high": 11.0 if is_signal else 10.1,
    "low": 9.8 if is_signal else 9.9,
    "close": 11.0 if is_signal else 10.0,
    "pre_close": 10.0,
    "volume": volume,
    "cumulative_dr": 1.0,
    "is_suspended": False,
    "is_st": False,
    "is_tradeable": True,
  }


@pytest.mark.asyncio
async def test_recent_candidates_loads_ma20_history_but_displays_seven_days(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  start = date(2026, 8, 24)
  dates = [start + timedelta(days=position) for position in range(27)]
  rows = [_row(trade_date, position) for position, trade_date in enumerate(dates)]
  repository = TripleVolumeRepository()
  trade_dates = AsyncMock(return_value=dates)
  fetchall = AsyncMock(return_value=rows)
  monkeypatch.setattr(repository, "_trade_dates", trade_dates)
  monkeypatch.setattr(repository, "_fetchall", fetchall)

  result = await repository.recent_candidates()

  trade_dates.assert_awaited_once_with(27)
  assert fetchall.await_args.args[1] == (dates[0], dates[-1])
  assert result["window_start"] == dates[20]
  assert result["trading_days"] == dates[20:]
  assert len(result["trading_days"]) == 7
  assert [candidate["signal_date"] for candidate in result["candidates"]] == [dates[20]]
  assert result["candidates"][0]["volume_ratio"] == 3.0
  assert result["candidates"][0]["five_day_average_volume_ratio"] == 3.0
  assert result["candidates"][0]["consolidation_range_ratio"] == 0.02
  assert result["candidates"][0]["consolidation_slope_per_day"] == 0.0
  assert result["candidates"][0]["consolidation_atr_ratio"] == 0.02
  assert result["candidates"][0]["consolidation_volume_ratio_5_to_20"] == pytest.approx(
    100.0 / 115.0,
  )
  assert result["candidates"][0]["signal_limit_up"] is True
