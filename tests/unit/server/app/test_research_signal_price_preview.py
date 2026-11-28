from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

import pytest
from httpx import ASGITransport, AsyncClient

from src.server.app.ashare_research import router
from src.server.auth.research_session import get_research_user_id
from src.server.services.research_signal_service import ResearchSignalService
from tests.conftest import create_test_app


@pytest.mark.asyncio
async def test_price_preview_serializes_decimal_fields_as_json_numbers(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  async def list_preview(
    _self: ResearchSignalService,
    _user_id: str,
    _dataset_id: str,
    _limit: int,
  ) -> list[dict[str, Any]]:
    timestamp = datetime(2026, 6, 26, tzinfo=timezone.utc)
    return [{
      "factor_time": timestamp,
      "available_at": timestamp,
      "factor_value": Decimal("-0.0320"),
      "quality_status": "calculated",
      "open_price": Decimal("153.7000"),
      "high_price": Decimal("156.2200"),
      "low_price": Decimal("146.5000"),
      "close_price": Decimal("148.7600"),
      "volume": Decimal("33874123.0000"),
    }]

  monkeypatch.setattr(
    ResearchSignalService,
    "list_factor_price_preview",
    list_preview,
  )
  app = create_test_app(router)
  app.dependency_overrides[get_research_user_id] = lambda: "research-user-1"

  async with AsyncClient(
    transport=ASGITransport(app=app),
    base_url="http://test",
  ) as client:
    response = await client.get(
      "/api/v1/ashare-research/signal-assets/"
      "factor-value-datasets/dataset-1/price-preview",
    )

  assert response.status_code == 200
  record = response.json()[0]
  assert record["factor_value"] == -0.032
  assert record["open_price"] == 153.7
  assert record["high_price"] == 156.22
  assert record["low_price"] == 146.5
  assert record["close_price"] == 148.76
  assert record["volume"] == 33874123.0
  assert all(
    not isinstance(record[field], str)
    for field in (
      "factor_value",
      "open_price",
      "high_price",
      "low_price",
      "close_price",
      "volume",
    )
  )
