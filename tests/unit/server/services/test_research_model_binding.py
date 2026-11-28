from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from src.server.models.research_signals import CreateModelVersionRequest
from src.server.services import research_signal_service
from src.server.services.research_signal_service import ResearchSignalService


def _model_source(factor_key: str = "momentum_20", version: int = 1) -> str:
  return f'''INPUT_CONTRACT = {{
  "timeframe": "1d",
  "missingPolicy": "skip_signal",
  "features": {{"factor_value": {{"source": "factor:{factor_key}:{version}"}}}},
}}

def predict(features):
  return "UP" if features["factor_value"] > 0 else "DOWN"
'''


@pytest.mark.asyncio
async def test_model_creation_binds_the_selected_published_factor(monkeypatch: pytest.MonkeyPatch) -> None:
  factor_definition_id = uuid4()
  create_model = AsyncMock(return_value={"model_version_id": uuid4()})
  monkeypatch.setattr(
    research_signal_service.repository,
    "get_factor_definition",
    AsyncMock(return_value={"status": "published", "factor_key": "momentum_20", "version": 1}),
  )
  monkeypatch.setattr(research_signal_service.repository, "create_model_version", create_model)
  request = CreateModelVersionRequest(
    model_key="trend_model",
    display_name="Trend model",
    label_schema_id=uuid4(),
    factor_definition_id=factor_definition_id,
    source_code=_model_source(),
  )

  await ResearchSignalService().create_model_version("user-1", request)

  payload = create_model.await_args.args[1]
  assert payload["factor_definition_id"] == factor_definition_id
  assert payload["input_contract"]["features"]["factor_value"]["source"] == "factor:momentum_20:1"


@pytest.mark.asyncio
async def test_model_creation_rejects_a_source_for_another_factor(monkeypatch: pytest.MonkeyPatch) -> None:
  monkeypatch.setattr(
    research_signal_service.repository,
    "get_factor_definition",
    AsyncMock(return_value={"status": "published", "factor_key": "momentum_20", "version": 2}),
  )
  request = CreateModelVersionRequest(
    model_key="trend_model",
    display_name="Trend model",
    label_schema_id=uuid4(),
    factor_definition_id=uuid4(),
    source_code=_model_source(version=1),
  )

  with pytest.raises(ValueError, match="与所选因子版本"):
    await ResearchSignalService().create_model_version("user-1", request)
