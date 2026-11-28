"""Read-only endpoint for recent triple-volume candidates."""

from __future__ import annotations

from fastapi import APIRouter

from src.server.services.triple_volume_repository import TripleVolumeRepository
from src.server.services.triple_volume_strategy import (
  CONSOLIDATION_ATR_PERIOD,
  CONSOLIDATION_ATR_RATIO_THRESHOLD,
  CONSOLIDATION_RANGE_RATIO_THRESHOLD,
  CONSOLIDATION_SLOPE_ABS_THRESHOLD,
  CONSOLIDATION_VOLUME_SHORT_WINDOW,
  CONSOLIDATION_WINDOW,
  TRIPLE_VOLUME_REFERENCE_DAYS,
)

router = APIRouter(prefix="/api/v1/triple-volume", tags=["Triple Volume"])


@router.get("/candidates")
async def candidates() -> dict:
  result = await TripleVolumeRepository().recent_candidates()
  return {
    **result,
    "count": len(result["candidates"]),
    "rule": {
      "volume_ratio": 3.0,
      "volume_reference": "previous_trading_day",
      "additional_volume_reference": "previous_5_trading_days_average",
      "volume_average_days": TRIPLE_VOLUME_REFERENCE_DAYS,
      "volume_logic": "all",
      "requires_positive_close": True,
      "positive_close_reference": "previous_close",
      "close_above_moving_averages": [5, 10, 20],
      "consolidation": {
        "window": CONSOLIDATION_WINDOW,
        "exclude_signal_day": True,
        "range_ratio_threshold": CONSOLIDATION_RANGE_RATIO_THRESHOLD,
        "slope_abs_per_day_threshold": CONSOLIDATION_SLOPE_ABS_THRESHOLD,
        "atr_period": CONSOLIDATION_ATR_PERIOD,
        "atr_ratio_threshold": CONSOLIDATION_ATR_RATIO_THRESHOLD,
        "atr_method": "simple_true_range_mean",
        "volume_short_window": CONSOLIDATION_VOLUME_SHORT_WINDOW,
        "volume_long_window": CONSOLIDATION_WINDOW,
        "volume_ratio_threshold": 1.0,
        "price_basis": "adjusted_ohlc",
        "volume_basis": "raw_volume",
        "slope_method": "ordinary_least_squares_x_0_to_19",
        "strict_less_than": True,
      },
      "support": "signal_day_low",
      "entry_days": [2, 3],
      "entry_ratio_each": 0.25,
      "display_trading_days": 7,
      "excluded_boards": ["创业板", "科创板", "北交所"],
      "t1_rejection": {
        "bearish_candle": True,
        "volume_greater_than_signal_day": True,
      },
    },
  }
