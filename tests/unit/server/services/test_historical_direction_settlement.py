from datetime import date, timedelta
from decimal import Decimal

from src.server.services.historical_direction_settlement import calculate_adx, settle_actual_label
from src.server.services.historical_direction_label_service import _CONCURRENCY


def _bar(index: int, high: str, low: str, close: str, open_price: str = "10") -> dict[str, object]:
  return {
    "trade_date": date(2026, 1, 1) + timedelta(days=index),
    "open": Decimal(open_price),
    "high": Decimal(high),
    "low": Decimal(low),
    "close": Decimal(close),
  }


def test_settle_actual_label_uses_adx14_for_trend_up() -> None:
  bars = [_bar(index, str(11 + index), str(9 + index), str(10.5 + index), str(10 + index)) for index in range(30)]

  actual, reason = settle_actual_label(bars, bars[-1]["trade_date"])

  assert reason is None
  assert actual is not None
  assert actual.label == "TREND_UP"
  assert calculate_adx(bars) == 100.0


def test_settle_actual_label_uses_adx14_for_range_down() -> None:
  bars = [_bar(index, "10.5", "9.5", "10", "10") for index in range(29)]
  bars.append(_bar(29, "10.5", "9.5", "9.9", "10"))

  actual, reason = settle_actual_label(bars, bars[-1]["trade_date"])

  assert reason is None
  assert actual is not None
  assert actual.label == "RANGE_DOWN"
  assert calculate_adx(bars) == 0.0


def test_settle_actual_label_reports_missing_history() -> None:
  bars = [_bar(index, "10.5", "9.5", "10") for index in range(20)]

  actual, reason = settle_actual_label(bars, bars[-1]["trade_date"])

  assert actual is None
  assert reason == "ADX14 计算所需日线不足或 OHLC 不完整"


def test_historical_label_concurrency_is_bounded() -> None:
  assert 1 <= _CONCURRENCY <= 8
