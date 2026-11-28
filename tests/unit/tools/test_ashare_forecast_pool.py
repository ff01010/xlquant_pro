"""Tests for the research-pool trend forecast tool."""

from __future__ import annotations

from unittest import IsolatedAsyncioTestCase

from src.server.models.ashare_research import TrendForecastSnapshot
from src.tools.ashare_forecast import tool as forecast_tool


def _snapshot(symbol: str) -> TrendForecastSnapshot:
  return TrendForecastSnapshot.model_validate({
    "symbol": symbol,
    "as_of": "2026-07-29T09:30:00+08:00",
    "target_date": "2026-07-30",
    "data_cutoff": "2026-07-28",
    "forecast_scope": "next_session",
    "components": {
      "wavelet": {"target": "close", "score": 0.7, "label": "bull"},
      "analog": {"target": "close", "up": 0.6, "flat": 0.2, "down": 0.2},
      "logistic_6f": {"target": "close", "up": 0.65, "down": 0.35},
    },
    "research_view": {
      "bull": 0.6,
      "range": 0.25,
      "bear": 0.15,
      "regime": "bull",
      "confidence": "medium",
      "conflict": False,
      "mode": "aligned_bull",
    },
    "quality": {"coverage": 1.0, "fresh": True, "warnings": []},
    "model_versions": {"wavelet": "v1", "analog": "v1", "logistic_6f": "v1"},
    "production_status": {"ready": True, "reason": "测试快照"},
  })


class _FakeResearchService:
  async def get_pool(self) -> dict[str, object]:
    return {
      "pool_name": "test_pool",
      "items": [
        {"stock": {"symbol": "688001.SH"}},
        {"stock": {"symbol": "688002.SH"}},
      ],
    }

  async def create_forecast_run(
    self, symbol: str, target_date: str | None, idempotency_key: str | None,
  ) -> dict[str, str]:
    del idempotency_key
    return {
      "task_id": f"task-{symbol}",
      "status": "PENDING",
      "symbol": symbol,
      "target_date": target_date or "2026-07-30",
    }

  async def get_forecast_run(self, task_id: str) -> dict[str, str]:
    return {"task_id": task_id, "status": "SUCCEEDED"}

  async def get_forecast_snapshot(self, symbol: str) -> TrendForecastSnapshot | None:
    return _snapshot(symbol) if symbol == "688001.SH" else None


class ResearchPoolForecastToolTests(IsolatedAsyncioTestCase):
  async def test_pool_tool_keeps_missing_snapshot_honest(self) -> None:
    original_service = forecast_tool.AshareResearchService
    forecast_tool.AshareResearchService = _FakeResearchService
    try:
      content, artifact = await forecast_tool.run_research_pool_trend_forecasts.coroutine(
        config={},
        target_date="2026-07-30",
      )
    finally:
      forecast_tool.AshareResearchService = original_service

    self.assertIn("共 2 只，已生成快照 1 只", content)
    self.assertIn("688002.SH：状态 SUCCEEDED", content)
    self.assertEqual(artifact["kind"], "ashare_forecast_pool")
    self.assertIsNotNone(artifact["items"][0]["snapshot"])
    self.assertIsNone(artifact["items"][1]["snapshot"])
