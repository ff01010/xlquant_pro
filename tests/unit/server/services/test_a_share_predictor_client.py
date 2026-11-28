from unittest.mock import AsyncMock

import pytest

from src.server.services.a_share_predictor_client import ASharePredictorClient


@pytest.mark.asyncio
async def test_create_prediction_forwards_midday_contract() -> None:
  client = object.__new__(ASharePredictorClient)
  client._request = AsyncMock(return_value={"task_id": "task-1", "status": "PENDING"})

  await client.create_prediction(
    "688981.SH",
    "2026-08-05",
    "langalpha-forecast:MIDDAY:688981.SH:2026-08-05",
    run_slot="MIDDAY",
    context_markets=[],
  )

  client._request.assert_awaited_once_with(
    "POST",
    "/api/v1/predictions",
    headers={"Idempotency-Key": "langalpha-forecast:MIDDAY:688981.SH:2026-08-05"},
    json={
      "predict_date": "2026-08-05",
      "stock_codes": ["688981.SH"],
      "force_refresh_sentiment": False,
      "run_slot": "MIDDAY",
      "context_markets": [],
    },
  )


@pytest.mark.asyncio
async def test_get_latest_snapshot_forwards_run_slot() -> None:
  client = object.__new__(ASharePredictorClient)
  client._request = AsyncMock(side_effect=Exception("not used"))

  with pytest.raises(Exception, match="not used"):
    await client.get_latest_snapshot("688981.SH", "MIDDAY")

  client._request.assert_awaited_once_with(
    "GET",
    "/api/v1/forecast-snapshots/688981.SH/latest",
    params={"run_slot": "MIDDAY"},
  )
