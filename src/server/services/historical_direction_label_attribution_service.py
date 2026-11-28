"""Auditable LLM attribution for settled historical-label misses."""

from __future__ import annotations

import asyncio
import json
import logging
from statistics import median
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from src.config.env import (
  HISTORICAL_ATTRIBUTION_CONCURRENCY,
  HISTORICAL_ATTRIBUTION_LLM_TIMEOUT_SECONDS,
  HISTORICAL_ATTRIBUTION_STALE_SECONDS,
)
from src.server.database import historical_direction_labels as repository

logger = logging.getLogger(__name__)
_CONCURRENCY = max(1, min(HISTORICAL_ATTRIBUTION_CONCURRENCY, 4))
_PRIMARY_CATEGORIES = (
  "OPENING_GAP",
  "INTRADAY_REVERSAL",
  "VOLATILITY_BREAKOUT",
  "EXTERNAL_MARKET_DIVERGENCE",
  "NEWS_EVENT_MISSING",
  "MODEL_SIGNAL_CONFLICT",
  "DATA_QUALITY",
  "HORIZON_MISMATCH",
  "NO_CLEAR_CAUSE",
)
_ACTIONS = (
  "ADD_DATA",
  "CONFLICT_DOWNWEIGHT",
  "ABSTAIN",
  "ADJUST_FEATURE",
  "VALIDATE_HORIZON",
  "NO_ACTION",
)


class HistoricalAttributionOutput(BaseModel):
  """A bounded hypothesis, never a claim of market causality."""

  primary_category: Literal[
    "OPENING_GAP", "INTRADAY_REVERSAL", "VOLATILITY_BREAKOUT",
    "EXTERNAL_MARKET_DIVERGENCE", "NEWS_EVENT_MISSING",
    "MODEL_SIGNAL_CONFLICT", "DATA_QUALITY", "HORIZON_MISMATCH",
    "NO_CLEAR_CAUSE",
  ]
  secondary_categories: list[str] = Field(default_factory=list, max_length=2)
  summary: str = Field(min_length=8, max_length=360)
  evidence: list[str] = Field(min_length=1, max_length=3)
  recommended_action: Literal[
    "ADD_DATA", "CONFLICT_DOWNWEIGHT", "ABSTAIN", "ADJUST_FEATURE",
    "VALIDATE_HORIZON", "NO_ACTION",
  ]
  confidence: Literal["low", "medium", "high"]

  @model_validator(mode="after")
  def validate_categories(self) -> "HistoricalAttributionOutput":
    if self.primary_category not in _PRIMARY_CATEGORIES:
      raise ValueError("主错因不在允许分类中")
    if self.recommended_action not in _ACTIONS:
      raise ValueError("建议动作不在允许范围内")
    if self.primary_category in self.secondary_categories:
      raise ValueError("次错因不能重复主错因")
    if len(set(self.secondary_categories)) != len(self.secondary_categories):
      raise ValueError("次错因不能重复")
    if any(item not in _PRIMARY_CATEGORIES for item in self.secondary_categories):
      raise ValueError("次错因不在允许分类中")
    return self


class HistoricalDirectionLabelAttributionService:
  """Consume the durable attribution queue with bounded, recoverable concurrency."""

  async def run_once(self, limit: int = 8, run_id: str | None = None) -> dict[str, int]:
    recovered = await repository.requeue_stale_attributions(HISTORICAL_ATTRIBUTION_STALE_SECONDS)
    claimed = await repository.claim_pending_attributions(limit, run_id)
    totals = {
      "completed": 0, "failed": 0, "unresolved": 0,
      "recovered": recovered, "claimed": len(claimed),
    }
    semaphore = asyncio.Semaphore(_CONCURRENCY)
    results = await asyncio.gather(*(self._process(item, semaphore) for item in claimed))
    for status in results:
      if status in totals:
        totals[status] += 1
    return totals

  async def run_until_idle(self, run_id: str) -> dict[str, int]:
    """Drain one user-requested run in bounded batches without multiplying concurrency."""

    totals = {"completed": 0, "failed": 0, "unresolved": 0, "recovered": 0, "claimed": 0}
    while True:
      result = await self.run_once(run_id=run_id)
      for key in totals:
        totals[key] += result[key]
      if result["claimed"] == 0:
        return totals

  async def _process(self, attribution_id: str, semaphore: asyncio.Semaphore) -> str:
    async with semaphore:
      try:
        context = await repository.get_attribution_context(attribution_id)
        if context is None:
          return "failed"
        bars = await repository.get_pre_target_bars(
          str(context["symbol"]), context["target_date"],
        )
        snapshot = self._analysis_snapshot(context, bars)
        analysis = await asyncio.wait_for(
          self._attribute(str(context["user_id"]), snapshot),
          timeout=HISTORICAL_ATTRIBUTION_LLM_TIMEOUT_SECONDS,
        )
        analysis = self._remove_unavailable_categories(analysis, snapshot)
        saved = await repository.complete_attribution(
          attribution_id, snapshot, analysis.model_dump(mode="json"),
        )
        if not saved:
          logger.info("historical_attribution.discarded id=%s", attribution_id)
          return "failed"
        return "unresolved" if analysis.primary_category == "NO_CLEAR_CAUSE" else "completed"
      except Exception as error:
        logger.exception("historical_attribution.failed id=%s", attribution_id)
        await repository.fail_attribution(attribution_id, str(error))
        return "failed"

  async def _attribute(
    self, user_id: str, snapshot: dict[str, Any],
  ) -> HistoricalAttributionOutput:
    from src.server.app import setup
    from src.server.database.api_keys import is_byok_active
    from src.server.services.llm_service import LLMService

    service = LLMService(agent_config=setup.agent_config, logger=logger)
    return await service.complete(
      user_id=user_id,
      mode="flash",
      request_model=None,
      is_byok=await is_byok_active(user_id),
      response_schema=HistoricalAttributionOutput,
      system_prompt=(
        "你是A股日预测错误归因分析器。归因是分析假设，不是市场因果事实。"
        "只能使用输入中的冻结预测、实际日线结算和确定性事实；不得编造新闻、公告、资金、外围市场或盘中路径。"
        "若新闻或外围市场标记为缺失，只能说明无法验证，不能指认具体事件。"
        "日线OHLC无法证明盘中价格先后顺序，除非事实明确提供，不得把日线形态断言为盘中反转。"
        "当前没有首小时真实标签，HORIZON_MISMATCH 只能在输入提供首小时对照时使用；否则选择 NO_CLEAR_CAUSE。"
        "从固定分类中选择一个主因和最多两个不重复次因，并让每条证据可回溯至输入事实。"
      ),
      user_prompt=json.dumps(snapshot, ensure_ascii=False, default=str),
    )

  @staticmethod
  def _analysis_snapshot(context: dict[str, Any], bars: list[dict[str, Any]]) -> dict[str, Any]:
    target_open = _number(context.get("target_open"))
    target_high = _number(context.get("target_high"))
    target_low = _number(context.get("target_low"))
    target_close = _number(context.get("target_close"))
    previous_close = _number(context.get("target_previous_close"))
    missing_ohlc = any(value is None for value in (target_open, target_high, target_low, target_close, previous_close))
    gap_percent = _change(target_open, previous_close)
    day_return = _change(target_close, target_open)
    day_range = _fraction(
      (target_high - target_low) if target_high is not None and target_low is not None else None,
      previous_close,
    )
    historical_ranges = [_daily_range(item) for item in bars]
    historical_ranges = [item for item in historical_ranges if item is not None]
    median_range = median(historical_ranges) if historical_ranges else None
    volatility_ratio = day_range / median_range if day_range is not None and median_range and median_range > 0 else None
    reversal_candidate = (
      gap_percent is not None and day_return is not None
      and abs(gap_percent) >= 0.005 and abs(day_return) >= 0.005
      and gap_percent * day_return < 0
    )
    input_snapshot = context.get("input_snapshot") if isinstance(context.get("input_snapshot"), dict) else {}
    prediction_evidence = context.get("prediction_evidence") if isinstance(context.get("prediction_evidence"), list) else []
    data_warnings = input_snapshot.get("data_warnings") if isinstance(input_snapshot, dict) else []
    return {
      "version": "historical-attribution-v1",
      "model_version": "configured-flash",
      "prompt_version": "historical-attribution-v1",
      "prediction": {
        "symbol": context.get("symbol"),
        "prediction_date": _date_text(context.get("prediction_date")),
        "target_date": _date_text(context.get("target_date")),
        "predicted_label": context.get("predicted_label"),
        "predicted_direction": context.get("predicted_direction"),
        "predicted_regime": context.get("predicted_regime"),
        "prediction_model_version": context.get("model_version"),
        "evidence": prediction_evidence,
        "input_warnings": data_warnings,
      },
      "actual": {
        "actual_label": context.get("actual_label"),
        "actual_direction": context.get("actual_direction"),
        "actual_regime": context.get("actual_regime"),
        "direction_correct": context.get("direction_correct"),
        "regime_correct": context.get("regime_correct"),
        "target_ohlc": {
          "open": target_open, "high": target_high, "low": target_low,
          "close": target_close, "previous_close": previous_close,
        },
      },
      "deterministic_facts": {
        "opening_gap_percent": gap_percent,
        "open_to_close_return": day_return,
        "daily_range_percent": day_range,
        "prior_20_day_median_range_percent": median_range,
        "volatility_ratio": volatility_ratio,
        "daily_bar_reversal_candidate": reversal_candidate,
        "intraday_path_available": False,
        "target_ohlc_missing": missing_ohlc,
        "prior_range_sample_count": len(historical_ranges),
      },
      "data_coverage": {
        "news_snapshot_available": False,
        "external_market_snapshot_available": False,
        "minute_bars_available": False,
        "coverage_note": "当前历史标签输入未冻结新闻、外围指数或分钟行情快照。",
      },
    }

  @staticmethod
  def _remove_unavailable_categories(
    analysis: HistoricalAttributionOutput,
    snapshot: dict[str, Any],
  ) -> HistoricalAttributionOutput:
    """Prevent a fluent model from treating daily OHLC as minute-path evidence."""

    facts = snapshot.get("deterministic_facts")
    path_available = isinstance(facts, dict) and facts.get("intraday_path_available") is True
    if path_available or "INTRADAY_REVERSAL" not in (
      analysis.primary_category, *analysis.secondary_categories,
    ):
      return analysis
    remaining = [
      category for category in analysis.secondary_categories
      if category != "INTRADAY_REVERSAL"
    ]
    primary = analysis.primary_category
    if primary == "INTRADAY_REVERSAL":
      primary = remaining.pop(0) if remaining else "NO_CLEAR_CAUSE"
    return analysis.model_copy(update={
      "primary_category": primary,
      "secondary_categories": remaining,
    })


def _number(value: object) -> float | None:
  try:
    return float(value) if value is not None else None
  except (TypeError, ValueError):
    return None


def _change(numerator: float | None, denominator: float | None) -> float | None:
  if numerator is None or denominator is None or denominator == 0:
    return None
  return numerator / denominator - 1


def _fraction(numerator: float | None, denominator: float | None) -> float | None:
  if numerator is None or denominator is None or denominator == 0:
    return None
  return numerator / denominator


def _daily_range(bar: dict[str, Any]) -> float | None:
  high = _number(bar.get("high"))
  low = _number(bar.get("low"))
  previous_close = _number(bar.get("pre_close"))
  if high is None or low is None or previous_close is None or previous_close == 0:
    return None
  return (high - low) / previous_close


def _date_text(value: object) -> str | None:
  return value.isoformat() if hasattr(value, "isoformat") else None
