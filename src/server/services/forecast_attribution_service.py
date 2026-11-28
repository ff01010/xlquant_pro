"""LLM attribution for wrong forecasts without direct production prompt changes."""

from __future__ import annotations

import json
import logging
from typing import Literal

from pydantic import BaseModel, Field

from src.server.database.forecast_quality import (
  list_pending_attributions,
  save_attribution,
)
from src.server.services.llm_service import LLMService

logger = logging.getLogger(__name__)


class FailureAttribution(BaseModel):
  """Strict, reusable explanation for one settled directional miss."""

  primary_category: Literal[
    "market_regime", "signal_conflict", "data_quality", "event_risk",
    "threshold", "timing", "reasoning", "unknown",
  ]
  evidence: list[str] = Field(min_length=1, max_length=3)
  explanation: str = Field(min_length=8, max_length=360)
  prompt_adjustments: list[str] = Field(min_length=1, max_length=3)


class ForecastAttributionService:
  """Persist legacy forecast explanations as optimisation candidates only."""

  async def run_once(self, limit: int = 8) -> dict[str, int]:
    totals = {"completed": 0, "unavailable": 0}
    for row in await list_pending_attributions(limit):
      try:
        analysis = await self._attribute(row)
        await save_attribution(row["attribution_id"], "completed", analysis, None)
        totals["completed"] += 1
      except Exception as error:
        logger.exception("forecast_attribution.failed id=%s", row["attribution_id"])
        await save_attribution(row["attribution_id"], "unavailable", None, str(error)[:500])
        totals["unavailable"] += 1
    return totals

  async def _attribute(self, row: dict[str, object]) -> dict[str, object]:
    from src.server.app import setup

    service = LLMService(agent_config=setup.agent_config, logger=logger)
    result = await service.complete(
      user_id=str(row["user_id"]),
      mode="flash",
      request_model=None,
      is_byok=False,
      response_schema=FailureAttribution,
      system_prompt=(
        "你是A股预测质检器。只基于已冻结的预测结论和结算事实归因，不得编造新闻、价格或事件。"
        "输出可执行但保守的提示词改进建议；不得建议修改历史结果、绕过数据质量或放大风险。"
      ),
      user_prompt=json.dumps(row, ensure_ascii=False, default=str),
    )
    return result.model_dump(mode="json")
