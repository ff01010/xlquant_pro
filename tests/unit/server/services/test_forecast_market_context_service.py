from datetime import datetime
from unittest.mock import AsyncMock
from zoneinfo import ZoneInfo

import pytest

from src.server.services.forecast_market_context_service import ForecastMarketContextService


@pytest.mark.asyncio
async def test_read_combines_ashare_and_overseas_indices() -> None:
  service = ForecastMarketContextService()
  service._fetch_ashare = AsyncMock(return_value=[{
    "index_code": "000001.SH",
    "trade_date": datetime(2026, 8, 5).date(),
    "close": 3873.559,
    "pre_close": 3822.285,
    "change_amount": 51.274,
    "pct_chg": 1.341449,
    "volume": 360823797,
    "updated_at": datetime(2026, 8, 5, 11, 42, tzinfo=ZoneInfo("Asia/Shanghai")),
    "data_source": "qmt",
  }])
  service._fetch_overseas = AsyncMock(return_value=[{
    "index_code": "SOXX",
    "scheduled_at": datetime(2026, 8, 5, 4, 0, tzinfo=ZoneInfo("Asia/Shanghai")),
    "captured_at": datetime(2026, 8, 5, 4, 0, 20, tzinfo=ZoneInfo("Asia/Shanghai")),
    "price": 200.0,
    "previous_close": 198.0,
    "change_amount": 2.0,
    "pct_chg": 1.01,
    "volume": 1000,
    "data_source": "yfinance",
  }])

  context = await service.read("2026-08-05")

  assert context.ashare_indices[0].name == "上证综指"
  assert context.overseas_indices[0].name == "费城半导体 ETF（SOXX）"
  assert "深证成指" in context.missing_indices
  assert "韩国 KOSPI" in context.missing_indices
