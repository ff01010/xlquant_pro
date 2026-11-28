"""Project-agent MIDDAY research-pool forecasting for automations."""

from __future__ import annotations

import asyncio
import json
import logging
import math
from datetime import date, datetime
from typing import Any

from src.server.database.agent_forecast_assessment import save_assessment
from src.server.database.forecast_midday_snapshots import MiddaySnapshot
from src.server.database.forecast_quality import active_prompt_policy, get_previous_open_date
from src.server.models.ashare_research import (
  AgentForecastConclusion,
  AgentForecastEvidence,
  ForecastMarketContext,
)
from src.server.services.ashare_research_service import AshareResearchService
from src.server.services.forecast_intraday_source import ForecastIntradaySource
from src.server.services.forecast_market_context_service import ASHARE_INDICES, ForecastMarketContextService
from src.server.services.llm_service import LLMService

logger = logging.getLogger(__name__)
_RUN_CONFIG = {
  "PREOPEN": ("09:25:00", "本交易日趋势"),
  "MIDDAY": ("11:30:00", "今日午后走势"),
  "POSTCLOSE": ("15:00:00", "下一交易日趋势"),
}

class MiddayResearchPoolForecastService:
  """Persist the project agent's afternoon view for every active pool stock."""

  async def run(
    self,
    *,
    user_id: str,
    request_model: str | None,
    is_byok: bool,
    run_slot: str = "MIDDAY",
  ) -> dict[str, Any]:
    research = AshareResearchService()
    # PREOPEN/MIDDAY 预测本交易日：今天非交易日则跳过。
    # POSTCLOSE 预测下一交易日：不依赖今天是否交易日，用最近交易日做市场环境。
    if run_slot == "POSTCLOSE":
      latest = await research._expected_latest_date()
      if latest is None:
        return {"run_slot": run_slot, "status": "skipped", "detail": "未找到任何 A 股交易日"}
      market_date = latest.isoformat()
    else:
      try:
        market_date = await research.current_open_date()
      except ValueError as error:
        return {"run_slot": run_slot, "status": "skipped", "detail": str(error)}
    target_date = await research._next_open_date() if run_slot == "POSTCLOSE" else market_date
    cutoff_time, forecast_scope = _RUN_CONFIG[run_slot]
    data_cutoff = f"{market_date}T{cutoff_time}+08:00"
    pool = await research.get_pool(include_forecast_availability=False)
    symbols = [item["stock"]["symbol"] for item in pool["items"]]
    daily_date, snapshots, market_context = await self._load_market_inputs(
      run_slot, datetime.fromisoformat(data_cutoff), symbols,
    )
    results = await asyncio.gather(
      *(
        self._run_symbol(
          research,
          user_id,
          symbol,
          target_date,
          run_slot,
          data_cutoff,
          forecast_scope,
          market_context,
          request_model,
          is_byok,
          daily_date,
          snapshots.get(symbol),
        )
        for symbol in symbols
      ),
    )
    assessment_ids = [item["assessment_id"] for item in results if item["status"] == "completed"]
    return {
      "pool_name": pool.get("pool_name"),
      "target_date": target_date,
      "run_slot": run_slot,
      "total": len(symbols),
      "completed": len(assessment_ids),
      "unavailable": len(symbols) - len(assessment_ids),
      "assessment_ids": assessment_ids,
    }

  async def _load_market_inputs(
    self, run_slot: str, cutoff_at: datetime, symbols: list[str],
  ) -> tuple[date | None, dict[str, MiddaySnapshot], ForecastMarketContext]:
    market_date = cutoff_at.date()
    context_service = ForecastMarketContextService()
    if run_slot == "POSTCLOSE":
      return None, {}, await context_service.read(market_date.isoformat())
    daily_date = await get_previous_open_date(market_date)
    if daily_date is None:
      raise ValueError("缺少上一交易日，无法校验盘前研究数据")
    snapshots = (
      await ForecastIntradaySource().collect(cutoff_at, [*symbols, *ASHARE_INDICES])
      if run_slot == "MIDDAY" and symbols else {}
    )
    market_context = await context_service.read(
      market_date.isoformat(), ashare_date=daily_date, cutoff_at=cutoff_at,
      midday_snapshots=snapshots if run_slot == "MIDDAY" else None,
    )
    if market_context.missing_indices:
      logger.warning("forecast.market_context_missing slot=%s indices=%s", run_slot, market_context.missing_indices)
    return daily_date, snapshots, market_context

  async def _run_symbol(
    self,
    research: AshareResearchService,
    user_id: str,
    symbol: str,
    target_date: str,
    run_slot: str,
    data_cutoff: str,
    forecast_scope: str,
    market_context: ForecastMarketContext,
    request_model: str | None,
    is_byok: bool,
    daily_date: date | None = None,
    snapshot: MiddaySnapshot | None = None,
  ) -> dict[str, str]:
    try:
      local_research = await research.get_research(
        symbol,
        include_forecast_snapshot=False,
        as_of_date=daily_date,
      )
      if local_research is None:
        raise ValueError("本地研究数据不可用")
      reference = self._validated_reference(run_slot, data_cutoff, daily_date, local_research, snapshot)
      conclusion = await self._synthesize(
        user_id=user_id,
        target_date=target_date,
        data_cutoff=data_cutoff,
        forecast_scope=forecast_scope,
        local_research=local_research,
        market_context=market_context,
        request_model=request_model,
        is_byok=is_byok,
        run_slot=run_slot,
        snapshot=snapshot,
      )
      conclusion = _attach_market_context(conclusion, market_context)
      assessment = await save_assessment(
        user_id=user_id,
        symbol=symbol,
        target_date=target_date,
        run_slot=run_slot,
        source_task_id=None,
        data_cutoff=data_cutoff,
        source_snapshot=None,
        conclusion=conclusion.model_dump(mode="json"),
        status="completed",
        error_reason=None,
        reference_date=reference[0],
        reference_price=reference[1],
        reference_source=reference[2],
      )
      return {"symbol": symbol, "status": "completed", "assessment_id": str(assessment["assessment_id"])}
    except Exception as error:
      logger.exception("midday_forecast.failed symbol=%s", symbol)
      await save_assessment(
        user_id=user_id,
        symbol=symbol,
        target_date=target_date,
        run_slot=run_slot,
        source_task_id=None,
        data_cutoff=data_cutoff,
        source_snapshot=None,
        conclusion=None,
        status="unavailable",
        error_reason=str(error)[:500],
      )
      return {"symbol": symbol, "status": "unavailable"}

  async def _synthesize(
    self,
    *,
    user_id: str,
    target_date: str,
    data_cutoff: str,
    forecast_scope: str,
    local_research: dict[str, Any] | None,
    market_context: ForecastMarketContext,
    request_model: str | None,
    is_byok: bool,
    run_slot: str,
    snapshot: MiddaySnapshot | None = None,
  ) -> AgentForecastConclusion:
    from src.server.app import setup

    service = LLMService(agent_config=setup.agent_config, logger=logger)
    policy = await active_prompt_policy(run_slot)
    return await service.complete(
      user_id=user_id,
      mode="flash",
      request_model=request_model,
      is_byok=is_byok,
      response_schema=AgentForecastConclusion,
      system_prompt=(
        "You are the project's primary A-share forecast agent. Produce today's "
        f"{forecast_scope} forecast using only the supplied local research context. Do not "
        "use, request, mention, or infer any 06Agent result. Probabilities must sum "
        "to 1. The supplied market index context is mandatory evidence for the "
        "forecast. Use it to assess market risk appetite and include a factual "
        "'市场指数环境' evidence entry. Do not invent prices, news, financial "
        "metrics, or intraday facts, and do not treat missing indices as neutral."
        + (f" Apply these active quality guardrails: {policy.get('guardrails', [])}." if policy else "")
      ),
      user_prompt=json.dumps(
        {
          "target_date": target_date,
          "data_cutoff": data_cutoff,
          "forecast_scope": forecast_scope,
          "local_research": local_research,
          "market_context": market_context.model_dump(mode="json"),
          **({"morning_market": snapshot.model_dump(mode="json")} if snapshot else {}),
        },
        ensure_ascii=False,
      ),
    )

  def _validated_reference(
    self, run_slot: str, data_cutoff: str, daily_date: date | None,
    local_research: dict[str, Any], snapshot: MiddaySnapshot | None,
  ) -> tuple[date, float, str]:
    if daily_date and (not local_research["quality"]["fresh"] or local_research["features"] is None):
      raise ValueError("上一交易日个股日线或技术特征尚未入库")
    if run_slot == "MIDDAY":
      if snapshot is None or snapshot.cutoff_at != datetime.fromisoformat(data_cutoff):
        raise ValueError("缺少当日 11:30 已入库参考价")
      close = snapshot.morning_bar.close
      if not math.isfinite(close) or close <= 0:
        raise ValueError("当日 11:30 参考价无效")
      return snapshot.cutoff_at.date(), close, snapshot.data_source
    reference = self._local_reference(run_slot, data_cutoff, local_research)
    if reference is None or (daily_date and reference[0] != daily_date):
      raise ValueError("缺少该预测时段所需的本地收盘参考价")
    return reference

  @staticmethod
  def _local_reference(
    run_slot: str,
    data_cutoff: str,
    local_research: dict[str, Any],
  ) -> tuple[date, float, str] | None:
    if run_slot not in {"PREOPEN", "POSTCLOSE"}:
      return None
    price = local_research.get("price") if isinstance(local_research, dict) else None
    if not isinstance(price, dict) or price.get("as_of_date") is None or price.get("close") is None:
      return None
    price_date = date.fromisoformat(str(price["as_of_date"]))
    close = float(price["close"])
    if not math.isfinite(close) or close <= 0:
      return None
    if run_slot == "POSTCLOSE" and price_date.isoformat() != data_cutoff[:10]:
      return None
    return price_date, close, "local_daily_close"


def _attach_market_context(
  conclusion: AgentForecastConclusion,
  market_context: ForecastMarketContext,
) -> AgentForecastConclusion:
  """Persist the exact index inputs and guarantee visible market evidence."""

  entries = [*market_context.ashare_indices, *market_context.overseas_indices]
  detail = "；".join(
    f"{item.name} {item.pct_chg:+.2f}%" if item.pct_chg is not None else f"{item.name} 涨跌幅缺失"
    for item in entries
  )
  if market_context.missing_indices:
    detail = f"{detail}；缺失：{', '.join(market_context.missing_indices)}"
  evidence = AgentForecastEvidence(
    title="市场指数环境",
    conclusion=f"已纳入 {len(entries)} 项市场指数",
    detail=detail[:320] or "市场指数数据缺失，未将其视作中性信号。",
  )
  remaining = [
    item for item in conclusion.evidence
    if "市场" not in item.title and "指数" not in item.title
  ]
  warnings = list(conclusion.quality.warnings)
  if market_context.missing_indices:
    warnings.append(f"市场指数上下文缺失：{', '.join(market_context.missing_indices)}")
  return conclusion.model_copy(update={
    "market_context": market_context,
    "evidence": [evidence, *remaining[:3]],
    "quality": conclusion.quality.model_copy(update={"warnings": warnings}),
  })
