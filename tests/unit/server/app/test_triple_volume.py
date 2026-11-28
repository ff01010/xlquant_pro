from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from src.server.app.triple_volume import candidates
from src.server.services.triple_volume_repository import TripleVolumeRepository


@pytest.mark.asyncio
async def test_candidates_describes_both_volume_thresholds(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  monkeypatch.setattr(
    TripleVolumeRepository,
    "recent_candidates",
    AsyncMock(
      return_value={
        "as_of_date": None,
        "window_start": None,
        "trading_days": [],
        "candidates": [],
      },
    ),
  )

  result = await candidates()

  assert result["rule"]["volume_reference"] == "previous_trading_day"
  assert result["rule"]["additional_volume_reference"] == (
    "previous_5_trading_days_average"
  )
  assert result["rule"]["volume_average_days"] == 5
  assert result["rule"]["volume_logic"] == "all"
  assert result["rule"]["consolidation"] == {
    "window": 20,
    "exclude_signal_day": True,
    "range_ratio_threshold": 0.12,
    "slope_abs_per_day_threshold": 0.0015,
    "atr_period": 14,
    "atr_ratio_threshold": 0.03,
    "atr_method": "simple_true_range_mean",
    "volume_short_window": 5,
    "volume_long_window": 20,
    "volume_ratio_threshold": 1.0,
    "price_basis": "adjusted_ohlc",
    "volume_basis": "raw_volume",
    "slope_method": "ordinary_least_squares_x_0_to_19",
    "strict_less_than": True,
  }
