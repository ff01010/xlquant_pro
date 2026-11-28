from datetime import date

from src.server.services.stock_selection_review_service import (
  _VARIANTS,
  _variant_candidate,
  _variant_platform_valid,
)


def test_variant_requires_current_platform_instead_of_stale_shrink_mode() -> None:
  feature = {
    "trade_date": date(2026, 9, 4),
    "metrics": {
      "platform_ready": False,
      "platform_shrink_mode": "overall_low",
      "platform_end_date": "2026-06-18",
      "valid_breakout_cycle": False,
    },
  }

  assert not _variant_platform_valid(feature)


def test_variant_requires_current_platform_instead_of_old_breakout_cycle() -> None:
  current_platform = {
    "trade_date": date(2026, 9, 4),
    "metrics": {"platform_ready": True, "valid_breakout_cycle": False},
  }
  pullback_cycle = {
    "trade_date": date(2026, 9, 4),
    "metrics": {"platform_ready": False, "valid_breakout_cycle": True},
  }

  assert _variant_platform_valid(current_platform)
  assert not _variant_platform_valid(pullback_cycle)


def test_variants_do_not_require_or_research_removed_ma_slopes() -> None:
  feature = {
    "base_eligible": True,
    "trade_date": date(2026, 10, 9),
    "metrics": {
      "close": 12.0,
      "ma20": 11.5,
      "ma60": 11.0,
      "ma120": 10.5,
      "near120": 0.95,
      "near60": 0.98,
      "rs_percentile": 0.90,
      "max_drawdown60": 0.10,
      "atr_ratio": 0.04,
      "platform_ready": True,
      "valid_breakout_cycle": False,
    },
  }

  candidate, reasons = _variant_candidate(feature, {})

  assert candidate
  assert not reasons
  assert not any(
    key.startswith("slope")
    for overrides in _VARIANTS.values()
    for key in overrides
  )


def test_variant_does_not_require_moving_average_alignment() -> None:
  feature = {
    "base_eligible": True,
    "trade_date": date(2026, 10, 9),
    "metrics": {
      "close": 10.0,
      "ma20": 9.8,
      "ma60": 10.1,
      "ma120": 10.2,
      "near120": 0.95,
      "near60": 0.98,
      "rs_percentile": 0.90,
      "max_drawdown60": 0.10,
      "atr_ratio": 0.04,
      "platform_ready": True,
      "valid_breakout_cycle": False,
    },
  }

  candidate, reasons = _variant_candidate(feature, {})

  assert candidate
  assert not reasons


def test_variant_does_not_require_proximity_to_60_or_120_day_highs() -> None:
  feature = {
    "base_eligible": True,
    "trade_date": date(2026, 10, 9),
    "metrics": {
      "close": 10.0,
      "ma20": 9.8,
      "ma60": 10.1,
      "ma120": 10.2,
      "near120": 0.70,
      "near60": 0.75,
      "rs_percentile": 0.90,
      "max_drawdown60": 0.10,
      "atr_ratio": 0.04,
      "platform_ready": True,
      "valid_breakout_cycle": False,
    },
  }

  candidate, reasons = _variant_candidate(feature, {})

  assert candidate
  assert not reasons
