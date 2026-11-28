"""Background generation for frozen historical four-class labels."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field

from src.config.env import (
  HISTORICAL_LABEL_CONCURRENCY,
  HISTORICAL_LABEL_LLM_TIMEOUT_SECONDS,
  HISTORICAL_LABEL_MAX_ATTEMPTS,
  HISTORICAL_LABEL_REASONING_EFFORT,
  HISTORICAL_LABEL_RETRY_DELAYS_SECONDS,
)
from src.server.database import historical_direction_labels as repository
from src.server.services.historical_direction_label_attribution_service import (
  HistoricalDirectionLabelAttributionService,
)
from src.server.services.historical_direction_settlement import settle_actual_label

logger = logging.getLogger(__name__)
_CONCURRENCY = max(1, min(HISTORICAL_LABEL_CONCURRENCY, 8))
_MAX_TIMEOUT_RETRIES = max(0, HISTORICAL_LABEL_MAX_ATTEMPTS - 1)


class HistoricalDirectionAgentOutput(BaseModel):
  regime: Literal["TREND", "RANGE"]
  direction: Literal["UP", "DOWN"]
  confidence: Literal["low", "medium", "high"]
  evidence: list[str] = Field(min_length=1, max_length=3)

  @property
  def label(self) -> str:
    return f"{self.regime}_{self.direction}"


class HistoricalDirectionLabelService:
  """Run independently from the live three-slot forecast automation."""

  async def run(self, run_id: str) -> None:
    await repository.mark_running(run_id)
    while await repository.is_run_active(run_id):
      pending = await repository.list_pending_labels(run_id, _CONCURRENCY)
      if pending:
        await asyncio.gather(*(self._process(item) for item in pending))
        continue
      next_retry_at = await repository.get_next_retry_at(run_id)
      if next_retry_at is None:
        break
      await self._wait_for_retry(next_retry_at)
    if not await repository.is_run_active(run_id):
      return
    await self.settle(run_id)
    await repository.complete_run(run_id)
    await HistoricalDirectionLabelAttributionService().run_until_idle(run_id)

  async def settle(self, run_id: str) -> None:
    """Settle actual labels deterministically after model output is frozen."""

    for label in await repository.list_labels_for_settlement(run_id):
      bars = await repository.get_settlement_bars(label["symbol"], label["target_date"])
      actual, unresolved_reason = settle_actual_label(bars, label["target_date"])
      await repository.save_settlement(
        str(label["label_id"]),
        actual.actual_open if actual else None,
        actual.actual_close if actual else None,
        actual.direction if actual else None,
        actual.regime if actual else None,
        actual.label if actual else None,
        label["predicted_label"],
        unresolved_reason,
      )

  async def _process(self, item: dict[str, Any]) -> None:
    if not await repository.claim_label(str(item["label_id"])):
      return
    try:
      snapshot = await repository.get_input_snapshot(item["symbol"], item["prediction_date"])
      output = await asyncio.wait_for(
        self._predict(item["user_id"], snapshot, item["model_version"]),
        timeout=HISTORICAL_LABEL_LLM_TIMEOUT_SECONDS,
      )
      await repository.save_prediction(
        str(item["label_id"]), snapshot,
        {**output.model_dump(), "label": output.label},
      )
    except TimeoutError:
      await self._handle_timeout(item)
    except Exception as error:
      logger.exception("historical_direction_label.failed label_id=%s", item["label_id"])
      await repository.save_failure(str(item["label_id"]), self._error_reason(error))

  async def _handle_timeout(self, item: dict[str, Any]) -> None:
    retry_count = int(item.get("retry_count") or 0)
    label_id = str(item["label_id"])
    if retry_count < _MAX_TIMEOUT_RETRIES:
      delay_index = min(retry_count, len(HISTORICAL_LABEL_RETRY_DELAYS_SECONDS) - 1)
      delay_seconds = HISTORICAL_LABEL_RETRY_DELAYS_SECONDS[delay_index]
      retry = await repository.schedule_timeout_retry(
        label_id,
        "TimeoutError: 模型调用超过标签任务时限",
        delay_seconds,
        _MAX_TIMEOUT_RETRIES,
      )
      if retry is not None:
        logger.warning(
          "historical_direction_label.timeout_retry label_id=%s retry=%s next_retry_at=%s",
          label_id,
          retry["retry_count"],
          retry["next_retry_at"],
        )
        return
    logger.error("historical_direction_label.timeout_exhausted label_id=%s", label_id)
    await repository.save_failure(
      label_id,
      f"TimeoutError: 模型调用超过 {HISTORICAL_LABEL_LLM_TIMEOUT_SECONDS} 秒，已达到 "
      f"{HISTORICAL_LABEL_MAX_ATTEMPTS} 次尝试上限",
    )

  async def _wait_for_retry(self, next_retry_at: datetime) -> None:
    now = datetime.now(timezone.utc)
    retry_at = next_retry_at.astimezone(timezone.utc)
    delay_seconds = max(0.0, (retry_at - now).total_seconds())
    if delay_seconds:
      logger.info("historical_direction_label.waiting_retry seconds=%.1f", delay_seconds)
      await asyncio.sleep(delay_seconds)

  @staticmethod
  def _error_reason(error: Exception) -> str:
    message = str(error).strip()
    return f"{type(error).__name__}: {message}" if message else type(error).__name__

  async def _predict(
    self, user_id: str, snapshot: dict[str, Any], model_version: str,
  ) -> HistoricalDirectionAgentOutput:
    from src.server.app import setup
    from src.server.database.api_keys import is_byok_active
    from src.server.services.llm_service import LLMService

    service = LLMService(agent_config=setup.agent_config, logger=logger)
    is_byok = await is_byok_active(user_id)
    return await service.complete(
      user_id=user_id,
      mode="flash",
      request_model=None if model_version == "default" else model_version,
      is_byok=is_byok,
      reasoning_effort=HISTORICAL_LABEL_REASONING_EFFORT,
      disable_thinking=True,
      response_schema=HistoricalDirectionAgentOutput,
      system_prompt=(
        "你是 A 股历史预测标签生成器。只能使用输入快照中截至 data_cutoff 的事实，"
        "预测下一交易日的日线市场状态和方向。regime 仅能为 TREND 或 RANGE，"
        "direction 仅能为 UP 或 DOWN。不得引用目标交易日或之后的信息；数据缺失必须在 evidence 中说明。"
      ),
      user_prompt=json.dumps(snapshot, ensure_ascii=False, default=str),
    )
