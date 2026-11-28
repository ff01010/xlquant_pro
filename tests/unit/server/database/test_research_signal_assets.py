from typing import Any

import pytest

from src.server.database import research_signal_assets


@pytest.mark.asyncio
async def test_visible_prediction_dataset_accepts_shared_generated_assets(
  monkeypatch: pytest.MonkeyPatch,
) -> None:
  captured: dict[str, Any] = {}

  async def fake_fetch_one(query: str, parameters: tuple[Any, ...]) -> dict[str, Any]:
    captured["query"] = query
    captured["parameters"] = parameters
    return {"prediction_dataset_id": parameters[0], "status": "generated"}

  monkeypatch.setattr(research_signal_assets, "_fetch_one", fake_fetch_one)

  result = await research_signal_assets._visible_prediction_dataset("user-1", "prediction-1")

  assert result["status"] == "generated"
  assert "status IN ('generated', 'evaluated')" in captured["query"]
  assert captured["parameters"] == ("prediction-1", "user-1")
