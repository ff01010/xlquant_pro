from datetime import date, datetime
from unittest.mock import AsyncMock
from uuid import uuid4
from zoneinfo import ZoneInfo

import pytest

from src.server.models.research_signals import CreatePredictionDatasetRequest, RunPredictionDatasetRequest
from src.server.services import research_signal_service
from src.server.services.research_signal_service import (
  ResearchSignalService,
  _next_trade_dates,
  _parse_factor_source,
  _validate_prediction_binding,
)


MODEL_SOURCE = """INPUT_CONTRACT = {
  "timeframe": "1d",
  "missingPolicy": "skip_signal",
  "features": {"momentum": {"source": "factor:momentum_20:1"}},
}

def predict(features):
  return "UP" if features["momentum"] > 0 else "DOWN"
"""


def test_prediction_run_range_is_limited_to_one_year() -> None:
  with pytest.raises(ValueError, match="366"):
    RunPredictionDatasetRequest(start_date=date(2025, 1, 1), end_date=date(2026, 1, 3))


def test_parses_versioned_factor_source() -> None:
  assert _parse_factor_source("factor:ma20:2") == ("ma20", 2)

  with pytest.raises(ValueError, match="factorKey"):
    _parse_factor_source("factor:ma20")


def test_prediction_binding_rejects_a_different_factor_version() -> None:
  label_schema_id = uuid4()
  request = CreatePredictionDatasetRequest(
    dataset_key="prediction",
    display_name="Prediction",
    model_version_id=uuid4(),
    label_schema_id=label_schema_id,
    factor_value_dataset_id=uuid4(),
    timeframe="1d",
  )
  context = {
    "model_status": "published",
    "model_label_schema_id": label_schema_id,
    "model_factor_definition_id": request.factor_value_dataset_id,
    "dataset_factor_definition_id": request.factor_value_dataset_id,
    "input_contract": {
      "timeframe": "1d",
      "features": {"momentum": {"source": "factor:momentum_20:1"}},
    },
    "factor_dataset_status": "generated",
    "factor_timeframe": "1d",
    "factor_key": "momentum_20",
    "factor_version": 2,
  }

  with pytest.raises(ValueError, match="与所选因子值数据集"):
    _validate_prediction_binding(request, context)


def test_effective_time_uses_next_trade_calendar_day() -> None:
  source_dates = [date(2026, 1, 2), date(2026, 1, 5)]
  calendar_dates = [date(2026, 1, 5), date(2026, 1, 6)]

  assert _next_trade_dates(source_dates, calendar_dates) == {
    date(2026, 1, 2): date(2026, 1, 5),
    date(2026, 1, 5): date(2026, 1, 6),
  }


@pytest.mark.asyncio
async def test_prediction_run_reads_the_bound_frozen_factor_dataset(monkeypatch: pytest.MonkeyPatch) -> None:
  timezone = ZoneInfo("Asia/Shanghai")
  factor_dataset_id = uuid4()
  context = {
    "status": "draft",
    "factor_value_dataset_id": factor_dataset_id,
    "factor_dataset_status": "generated",
    "factor_instrument": "600519.SH",
    "factor_start_date": date(2026, 1, 2),
    "factor_end_date": date(2026, 1, 2),
    "factor_timeframe": "1d",
    "factor_key": "momentum_20",
    "factor_version": 1,
    "timeframe": "1d",
    "source_code": MODEL_SOURCE,
    "input_contract": {
      "timeframe": "1d",
      "missingPolicy": "skip_signal",
      "features": {"momentum": {"source": "factor:momentum_20:1"}},
    },
    "label_definitions": [{"label_id": "UP"}, {"label_id": "DOWN"}],
  }
  frozen_records = [{
    "instrument": "600519.SH",
    "factor_time": datetime(2026, 1, 2, 15, 0, tzinfo=timezone),
    "available_at": datetime(2026, 1, 2, 15, 0, tzinfo=timezone),
    "factor_value": 0.12,
    "quality_status": "calculated",
  }]
  list_records = AsyncMock(return_value=frozen_records)
  append_records = AsyncMock(return_value=1)
  monkeypatch.setattr(
    research_signal_service.repository,
    "get_prediction_execution_context",
    AsyncMock(return_value=context),
  )
  monkeypatch.setattr(research_signal_service.repository, "list_prediction_factor_records", list_records)
  monkeypatch.setattr(
    research_signal_service.repository,
    "fetch_next_trade_dates",
    AsyncMock(return_value=[date(2026, 1, 5)]),
  )
  monkeypatch.setattr(research_signal_service.repository, "append_prediction_records", append_records)

  result = await ResearchSignalService().run_prediction_dataset(
    "user-1",
    "prediction-1",
    RunPredictionDatasetRequest(start_date=date(2026, 1, 2), end_date=date(2026, 1, 2)),
  )

  assert result == {"accepted": 1, "predicted": 1, "missing": 0}
  list_records.assert_awaited_once_with(str(factor_dataset_id), date(2026, 1, 2), date(2026, 1, 2))
  saved_record = append_records.await_args.args[2][0]
  assert saved_record["instrument"] == "600519.SH"
  assert saved_record["predicted_label_id"] == "UP"
  assert saved_record["diagnostic"]["factorValueDatasetId"] == str(factor_dataset_id)
