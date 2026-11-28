"""A-share trend research endpoints backed by the local read-only database."""

from __future__ import annotations

import asyncio
import csv
import io
import logging
from datetime import date
from typing import Any

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Query
from fastapi.responses import StreamingResponse

from src.server.models.ashare_research import (
  AgentForecastAssessment,
  ForecastPerformanceDashboard,
  ForecastAttributionDashboard,
  ForecastSettlementPage,
  ForecastSettlementResult,
  ForecastHistoryResponse,
  HistoricalAttributionDashboard,
  HistoricalAttributionRunResponse,
  HistoricalAttributionTaskResponse,
  HistoricalLabelAttribution,
  HistoricalDirectionLabelRecord,
  HistoricalDirectionLabelRun,
  HistoricalDirectionLabelRunRequest,
  PredictionLedgerResponse,
  ForecastRunRequest,
  ForecastRunResponse,
  ForecastRunStatusResponse,
  ForecastRunSlot,
  ResearchDetailResponse,
  ResearchPoolItemRequest,
  ResearchPoolForecastResponse,
  ResearchPoolResponse,
  ResearchSearchResponse,
  TrendForecastSnapshot,
)
from src.server.models.research_signals import (
  ActionPolicyResponse,
  AppendPredictionRecordsRequest,
  BacktestLinkResponse,
  CreateActionPolicyRequest,
  ComputeFactorValuesRequest,
  CreateFactorDefinitionRequest,
  CreateLabelSchemaRequest,
  CreateModelVersionRequest,
  CreatePredictionDatasetRequest,
  CreateSignalDatasetRequest,
  LabelSchemaResponse,
  FactorDefinitionResponse,
  FactorPricePreviewResponse,
  FactorValueDatasetResponse,
  FactorValueRecordResponse,
  ModelVersionResponse,
  PredictionDatasetResponse,
  PredictionMetricsResponse,
  RunPredictionDatasetRequest,
  SignalDatasetResponse,
  SignalRecordResponse,
  SetPredictionEvaluationsRequest,
)
from src.server.database.agent_forecast_assessment import get_latest_assessment, list_forecast_dates
from src.server.database import historical_direction_labels as historical_labels
from src.server.services.ashare_research_service import (
  DEFAULT_RESEARCH_POOL_NAME,
  AshareResearchService,
)
from src.server.services.a_share_predictor_client import PredictorServiceError
from src.server.services.forecast_evaluation_service import ForecastEvaluationService
from src.server.database.forecast_quality import attribution_dashboard
from src.server.services.historical_direction_label_service import HistoricalDirectionLabelService
from src.server.services.historical_direction_label_attribution_service import (
  HistoricalDirectionLabelAttributionService,
)
from src.server.services.research_signal_service import ResearchSignalService
from src.server.auth.research_session import ResearchUserId
from src.server.utils.api import CurrentUserId

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/v1/ashare-research", tags=["A-share Research"])


@router.get("/stocks", response_model=ResearchSearchResponse)
async def search_stocks(
  user_id: CurrentUserId,
  q: str = Query("", max_length=60),
  limit: int = Query(12, ge=1, le=30),
) -> ResearchSearchResponse:
  """Search the local A-share security master by code or name."""
  try:
    service = AshareResearchService()
    results = await service.search_stocks(q, limit)
    return ResearchSearchResponse(query=q, results=results, count=len(results))
  except Exception as error:
    logger.exception("A-share stock search failed")
    raise HTTPException(status_code=503, detail="本地 A 股主数据暂不可用") from error


@router.get("/pool", response_model=ResearchPoolResponse)
async def get_research_pool(
  user_id: CurrentUserId,
  pool_name: str = Query(DEFAULT_RESEARCH_POOL_NAME, max_length=80),
) -> ResearchPoolResponse:
  """Return the configured local pool and its latest real data state."""
  try:
    service = AshareResearchService()
    result = await service.get_pool(
      pool_name,
      include_forecast_availability=False,
    )
    return ResearchPoolResponse.model_validate(result)
  except Exception as error:
    logger.exception("A-share research pool lookup failed")
    raise HTTPException(status_code=503, detail="本地 A 股研究池暂不可用") from error


@router.get("/pool/forecasts", response_model=ResearchPoolForecastResponse)
async def get_research_pool_forecasts(
  user_id: CurrentUserId,
  pool_name: str = Query(DEFAULT_RESEARCH_POOL_NAME, max_length=80),
  run_slot: ForecastRunSlot | None = Query(default=None),
  target_date: date | None = Query(default=None),
) -> ResearchPoolForecastResponse:
  """Return project-agent forecasts for all active research-pool stocks."""
  try:
    result = await AshareResearchService().get_project_pool_forecasts(
      user_id,
      pool_name,
      run_slot or "MIDDAY",
      target_date,
    )
    return ResearchPoolForecastResponse.model_validate(result)
  except Exception as error:
    logger.exception("A-share research-pool forecast lookup failed")
    raise HTTPException(status_code=503, detail="研究池预测总览暂不可用") from error


@router.post("/pool/items", response_model=ResearchPoolResponse)
async def add_research_pool_item(
  request: ResearchPoolItemRequest,
  user_id: CurrentUserId,
) -> ResearchPoolResponse:
  """Activate a data-covered stock in the current local research pool."""
  try:
    result = await AshareResearchService().add_pool_item(request.symbol, request.note)
    return ResearchPoolResponse.model_validate(result)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  except Exception as error:
    logger.exception("A-share research pool add failed | symbol=%s", request.symbol)
    raise HTTPException(status_code=503, detail="无法加入本地研究池") from error


@router.delete("/pool/items/{symbol}", response_model=ResearchPoolResponse)
async def remove_research_pool_item(
  symbol: str,
  user_id: CurrentUserId,
) -> ResearchPoolResponse:
  """End one active pool membership without deleting its history."""
  try:
    result = await AshareResearchService().remove_pool_item(symbol)
    return ResearchPoolResponse.model_validate(result)
  except ValueError as error:
    raise HTTPException(status_code=404, detail=str(error)) from error
  except Exception as error:
    logger.exception("A-share research pool removal failed | symbol=%s", symbol)
    raise HTTPException(status_code=503, detail="无法取消该标的的研究池关注") from error


@router.get("/stocks/{symbol}", response_model=ResearchDetailResponse)
async def get_stock_research(
  symbol: str,
  user_id: CurrentUserId,
) -> ResearchDetailResponse:
  """Return real local price, feature and prediction availability for one stock."""
  try:
    service = AshareResearchService()
    result = await service.get_research(
      symbol,
      include_forecast_snapshot=False,
    )
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  except Exception as error:
    logger.exception("A-share research lookup failed | symbol=%s", symbol)
    raise HTTPException(status_code=503, detail="本地 A 股研究数据暂不可用") from error
  if result is None:
    raise HTTPException(status_code=404, detail="未找到该股票的本地日线数据")
  return ResearchDetailResponse.model_validate(result)


@router.get("/stocks/{symbol}/ledger", response_model=PredictionLedgerResponse)
async def get_prediction_ledger(
  symbol: str,
  user_id: CurrentUserId,
  limit: int = Query(60, ge=1, le=180),
  run_slot: ForecastRunSlot | None = Query(default=None),
) -> PredictionLedgerResponse:
  """Return real persisted prediction runs and next-day settlement facts."""
  try:
    result = await AshareResearchService().get_ledger(symbol, limit, run_slot)
    return PredictionLedgerResponse.model_validate(result)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  except Exception as error:
    logger.exception("A-share prediction ledger lookup failed | symbol=%s", symbol)
    raise HTTPException(status_code=503, detail="本地预测账本暂不可用") from error


@router.get("/stocks/{symbol}/forecast", response_model=TrendForecastSnapshot)
async def get_trend_forecast_snapshot(
  symbol: str,
  user_id: CurrentUserId,
  run_slot: ForecastRunSlot | None = Query(default=None),
) -> TrendForecastSnapshot:
  """Return the forecast producer's full immutable payload for one stock."""
  try:
    snapshot = await AshareResearchService().get_forecast_snapshot(symbol, run_slot)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  except Exception as error:
    logger.exception("Trend forecast snapshot lookup failed | symbol=%s", symbol)
    raise HTTPException(status_code=503, detail="趋势预测快照暂不可用") from error
  if snapshot is None:
    raise HTTPException(status_code=404, detail="预测模块尚未写入该标的的趋势预测快照")
  return snapshot


@router.get("/stocks/{symbol}/agent-forecast", response_model=AgentForecastAssessment)
async def get_agent_forecast_assessment(
  symbol: str,
  user_id: CurrentUserId,
  run_slot: ForecastRunSlot = Query(default="MIDDAY"),
  target_date: date | None = Query(default=None),
) -> AgentForecastAssessment:
  """Return the project agent's persisted conclusion, never an on-read inference."""
  row = await get_latest_assessment(user_id, symbol, run_slot, target_date)
  if row is None:
    raise HTTPException(status_code=404, detail="项目综合预测尚未生成")
  return AgentForecastAssessment.model_validate(row)


@router.post("/stocks/{symbol}/forecast-runs", response_model=ForecastRunResponse, status_code=202)
async def create_trend_forecast_run(
  symbol: str,
  request: ForecastRunRequest,
  user_id: CurrentUserId,
  idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
) -> ForecastRunResponse:
  """Submit one research-pool stock to the remote A-share predictor."""
  try:
    result = await AshareResearchService().create_forecast_run(
      symbol,
      request.target_date,
      idempotency_key,
      request.run_slot,
      request.context_markets,
    )
    return ForecastRunResponse.model_validate(result)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  except PredictorServiceError as error:
    raise HTTPException(status_code=error.status_code, detail=error.detail) from error
  except Exception as error:
    logger.exception("Remote trend forecast creation failed | symbol=%s", symbol)
    raise HTTPException(status_code=503, detail="无法提交趋势预测任务") from error


@router.get("/forecast-runs/{task_id}", response_model=ForecastRunStatusResponse)
async def get_trend_forecast_run(
  task_id: str,
  user_id: CurrentUserId,
) -> ForecastRunStatusResponse:
  """Return a safe projection of one remote prediction task state."""
  try:
    result = await AshareResearchService().get_forecast_run(task_id)
    return ForecastRunStatusResponse.model_validate(result)
  except PredictorServiceError as error:
    raise HTTPException(status_code=error.status_code, detail=error.detail) from error
  except Exception as error:
    logger.exception("Remote trend forecast task lookup failed | task_id=%s", task_id)
    raise HTTPException(status_code=503, detail="趋势预测任务状态暂不可用") from error
@router.get("/forecast-history", response_model=ForecastHistoryResponse)
async def get_forecast_history(
  user_id: CurrentUserId,
  limit: int = Query(30, ge=1, le=90),
) -> ForecastHistoryResponse:
  """Return selectable project forecast dates and completed rounds."""
  rows = await list_forecast_dates(user_id, limit)
  return ForecastHistoryResponse.model_validate({"items": rows})


@router.get("/forecast-performance", response_model=ForecastPerformanceDashboard)
async def get_forecast_performance(user_id: CurrentUserId) -> ForecastPerformanceDashboard:
  """Return the persisted three-slot directional forecast scorecard."""

  return ForecastPerformanceDashboard.model_validate(
    await ForecastEvaluationService().dashboard(user_id)
  )


@router.get("/forecast-settlements", response_model=ForecastSettlementPage)
async def get_forecast_settlements(
  user_id: CurrentUserId,
  symbol: str | None = Query(default=None, max_length=24),
  result: ForecastSettlementResult | None = Query(default=None),
  run_slot: ForecastRunSlot | None = Query(default=None),
  limit: int = Query(default=30, ge=1, le=100),
  offset: int = Query(default=0, ge=0),
) -> ForecastSettlementPage:
  """Return individual live forecast outcomes without recomputing their facts."""

  payload = await ForecastEvaluationService().settlements(
    user_id,
    symbol,
    result,
    run_slot,
    limit,
    offset,
  )
  return ForecastSettlementPage.model_validate(payload)


@router.get("/forecast-error-attribution", response_model=ForecastAttributionDashboard)
async def get_forecast_error_attribution(user_id: CurrentUserId) -> ForecastAttributionDashboard:
  """Return persisted LLM explanations for settled live daily-prediction misses."""

  return ForecastAttributionDashboard.model_validate(await attribution_dashboard(user_id))


@router.post("/historical-label-runs", response_model=HistoricalDirectionLabelRun, status_code=202)
async def create_historical_label_run(
  request: HistoricalDirectionLabelRunRequest,
  background_tasks: BackgroundTasks,
  user_id: CurrentUserId,
) -> HistoricalDirectionLabelRun:
  """Queue historical labels without touching the live forecast automations."""

  stocks = await historical_labels.resolve_stocks(request.symbols)
  found = {str(item["stock_code"]).upper() for item in stocks}
  missing = [symbol for symbol in request.symbols if symbol not in found]
  if missing:
    raise HTTPException(status_code=422, detail=f"未找到本地日线覆盖的股票：{', '.join(missing)}")
  run = await historical_labels.create_run(user_id, request.model_dump(), stocks)
  background_tasks.add_task(HistoricalDirectionLabelService().run, str(run["run_id"]))
  return _run_response(run)


@router.get("/historical-label-runs", response_model=list[HistoricalDirectionLabelRun])
async def list_historical_label_runs(user_id: CurrentUserId) -> list[HistoricalDirectionLabelRun]:
  return [_run_response(run) for run in await historical_labels.list_runs(user_id)]


@router.get("/historical-label-runs/{run_id}", response_model=HistoricalDirectionLabelRun)
async def get_historical_label_run(run_id: str, user_id: CurrentUserId) -> HistoricalDirectionLabelRun:
  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  return _run_response(run)


@router.post("/historical-label-runs/{run_id}/retry", response_model=HistoricalDirectionLabelRun, status_code=202)
async def retry_historical_label_run(
  run_id: str,
  background_tasks: BackgroundTasks,
  user_id: CurrentUserId,
) -> HistoricalDirectionLabelRun:
  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  if run["status"] == "cancelled":
    raise HTTPException(status_code=409, detail="已取消批次不能重试")
  await historical_labels.retry_failed(run_id)
  background_tasks.add_task(HistoricalDirectionLabelService().run, run_id)
  refreshed = await historical_labels.get_run(user_id, run_id)
  return _run_response(refreshed or run)


@router.post("/historical-label-runs/{run_id}/cancel", response_model=HistoricalDirectionLabelRun, status_code=202)
async def cancel_historical_label_run(run_id: str, user_id: CurrentUserId) -> HistoricalDirectionLabelRun:
  """Stop unstarted historical labels while preserving completed audit records."""

  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  if not await historical_labels.cancel_run(user_id, run_id):
    raise HTTPException(status_code=409, detail="仅待处理或运行中的批次可以取消")
  cancelled = await historical_labels.get_run(user_id, run_id)
  return _run_response(cancelled or run)


@router.get("/historical-label-runs/{run_id}/labels", response_model=list[HistoricalDirectionLabelRecord])
async def list_historical_labels(
  run_id: str,
  user_id: CurrentUserId,
  limit: int = Query(300, ge=1, le=1000),
) -> list[HistoricalDirectionLabelRecord]:
  rows = await historical_labels.list_labels(user_id, run_id, limit)
  return [
    HistoricalDirectionLabelRecord.model_validate({
      **row,
      "label_id": str(row["label_id"]),
      "evidence": row.get("evidence") or [],
    })
    for row in rows
  ]


@router.get(
  "/historical-label-runs/{run_id}/attributions",
  response_model=HistoricalAttributionRunResponse,
)
async def list_historical_label_attributions(
  run_id: str,
  user_id: CurrentUserId,
) -> HistoricalAttributionRunResponse:
  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  summary = await historical_labels.attribution_summary(user_id, run_id)
  rows = await historical_labels.list_attributions(user_id, run_id)
  return HistoricalAttributionRunResponse.model_validate({
    "summary": summary,
    "items": [_attribution_response(row) for row in rows],
  })


@router.get(
  "/historical-labels/{label_id}/attribution",
  response_model=HistoricalLabelAttribution,
)
async def get_historical_label_attribution(
  label_id: str,
  user_id: CurrentUserId,
) -> HistoricalLabelAttribution:
  attribution = await historical_labels.get_attribution(user_id, label_id)
  if attribution is None:
    raise HTTPException(status_code=404, detail="该标签尚无归因记录")
  return HistoricalLabelAttribution.model_validate(_attribution_response(attribution))


@router.post(
  "/historical-label-runs/{run_id}/attributions/backfill",
  response_model=HistoricalAttributionTaskResponse,
  status_code=202,
)
async def backfill_historical_label_attributions(
  run_id: str,
  background_tasks: BackgroundTasks,
  user_id: CurrentUserId,
) -> HistoricalAttributionTaskResponse:
  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  if run["status"] != "completed":
    raise HTTPException(status_code=409, detail="仅已完成批次可补跑错误归因")
  queued_count = await historical_labels.backfill_attributions(user_id, run_id)
  _schedule_historical_attribution_backfill(run_id)
  return HistoricalAttributionTaskResponse(queued_count=queued_count, status="accepted")


@router.post(
  "/historical-label-runs/{run_id}/attributions/retry",
  response_model=HistoricalAttributionTaskResponse,
  status_code=202,
)
async def retry_historical_label_attributions(
  run_id: str,
  background_tasks: BackgroundTasks,
  user_id: CurrentUserId,
) -> HistoricalAttributionTaskResponse:
  run = await historical_labels.get_run(user_id, run_id)
  if run is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  if run["status"] != "completed":
    raise HTTPException(status_code=409, detail="仅已完成批次可重试错误归因")
  queued_count = await historical_labels.retry_attributions(user_id, run_id)
  _schedule_historical_attribution_backfill(run_id)
  return HistoricalAttributionTaskResponse(queued_count=queued_count, status="accepted")


@router.get(
  "/historical-label-attribution-dashboard",
  response_model=HistoricalAttributionDashboard,
)
async def get_historical_label_attribution_dashboard(
  user_id: CurrentUserId,
) -> HistoricalAttributionDashboard:
  payload = await historical_labels.attribution_dashboard(user_id)
  return HistoricalAttributionDashboard.model_validate({
    **payload,
    "symbols": [
      {"key": row["symbol"], "count": row["count"]}
      for row in payload.get("symbols", [])
    ],
    "months": [
      {"key": row["month"], "count": row["count"]}
      for row in payload.get("months", [])
    ],
  })


@router.get("/historical-label-runs/{run_id}/export")
async def export_historical_labels(run_id: str, user_id: CurrentUserId) -> StreamingResponse:
  rows = await historical_labels.list_labels(user_id, run_id, limit=1000)
  if not rows and await historical_labels.get_run(user_id, run_id) is None:
    raise HTTPException(status_code=404, detail="历史标签批次不存在")
  output = io.StringIO()
  fields = ["run_id", "symbol", "prediction_date", "target_date", "predicted_regime", "predicted_direction", "predicted_label", "confidence", "actual_open", "actual_close", "actual_regime", "actual_direction", "actual_label", "is_correct", "direction_correct", "regime_correct", "attribution_status", "attribution_primary_category", "status", "unresolved_reason"]
  writer = csv.DictWriter(output, fieldnames=fields)
  writer.writeheader()
  writer.writerows(_exportable_historical_label_rows(rows, fields))
  headers = {"Content-Disposition": f'attachment; filename="historical-labels-{run_id}.csv"'}
  return StreamingResponse(iter([output.getvalue()]), media_type="text/csv; charset=utf-8", headers=headers)


def _exportable_historical_label_rows(
  rows: list[dict[str, Any]], fields: list[str],
) -> list[dict[str, Any]]:
  """Keep CSV delivery limited to its documented business fields."""

  return [{field: row.get(field) for field in fields} for row in rows]


def _run_response(run: dict[str, object]) -> HistoricalDirectionLabelRun:
  snapshot = run.get("universe_snapshot") or []
  symbols = [str(item.get("stock_code")) for item in snapshot if isinstance(item, dict)]
  return HistoricalDirectionLabelRun.model_validate({**run, "run_id": str(run["run_id"]), "symbols": symbols})


def _attribution_response(attribution: dict[str, Any]) -> dict[str, Any]:
  """Convert database UUIDs and nullable JSON fields to the API contract."""

  return {
    **attribution,
    "attribution_id": str(attribution["attribution_id"]),
    "label_id": str(attribution["label_id"]),
    "run_id": str(attribution["run_id"]),
    "secondary_categories": attribution.get("secondary_categories") or [],
    "evidence": attribution.get("evidence") or [],
    "analysis_snapshot": attribution.get("analysis_snapshot") or {},
  }


def _schedule_historical_attribution_backfill(run_id: str) -> None:
  """Start durable queue consumption immediately and surface unexpected task failures."""

  task = asyncio.create_task(
    HistoricalDirectionLabelAttributionService().run_until_idle(run_id),
    name=f"historical_label_attribution:{run_id}",
  )
  task.add_done_callback(_log_historical_attribution_task_error)


def _log_historical_attribution_task_error(task: asyncio.Task[dict[str, int]]) -> None:
  try:
    task.result()
  except Exception:
    logger.exception("历史标签错误归因后台任务异常")


@router.get("/signal-assets/label-schemas", response_model=list[LabelSchemaResponse])
async def list_signal_label_schemas(user_id: ResearchUserId) -> list[LabelSchemaResponse]:
  rows = await ResearchSignalService().list_label_schemas(user_id)
  return [LabelSchemaResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/label-schemas", response_model=LabelSchemaResponse, status_code=201)
async def create_signal_label_schema(
  request: CreateLabelSchemaRequest,
  user_id: ResearchUserId,
) -> LabelSchemaResponse:
  return LabelSchemaResponse.model_validate(await ResearchSignalService().create_label_schema(user_id, request))


@router.post("/signal-assets/label-schemas/{label_schema_id}/publish", response_model=LabelSchemaResponse)
async def publish_signal_label_schema(label_schema_id: str, user_id: ResearchUserId) -> LabelSchemaResponse:
  result = await ResearchSignalService().publish_label_schema(user_id, label_schema_id)
  if result is None:
    raise HTTPException(status_code=404, detail="标签池不存在或不可发布")
  return LabelSchemaResponse.model_validate(result)


@router.get("/signal-assets/action-policies", response_model=list[ActionPolicyResponse])
async def list_signal_action_policies(user_id: ResearchUserId) -> list[ActionPolicyResponse]:
  rows = await ResearchSignalService().list_action_policies(user_id)
  return [ActionPolicyResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/action-policies", response_model=ActionPolicyResponse, status_code=201)
async def create_signal_action_policy(
  request: CreateActionPolicyRequest,
  user_id: ResearchUserId,
) -> ActionPolicyResponse:
  try:
    result = await ResearchSignalService().create_action_policy(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return ActionPolicyResponse.model_validate(result)


@router.post("/signal-assets/action-policies/{action_policy_id}/publish", response_model=ActionPolicyResponse)
async def publish_signal_action_policy(action_policy_id: str, user_id: ResearchUserId) -> ActionPolicyResponse:
  try:
    result = await ResearchSignalService().publish_action_policy(user_id, action_policy_id)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  if result is None:
    raise HTTPException(status_code=404, detail="动作策略不存在或不可发布")
  return ActionPolicyResponse.model_validate(result)


@router.get("/signal-assets/model-versions", response_model=list[ModelVersionResponse])
async def list_signal_model_versions(user_id: ResearchUserId) -> list[ModelVersionResponse]:
  rows = await ResearchSignalService().list_model_versions(user_id)
  return [ModelVersionResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/model-versions", response_model=ModelVersionResponse, status_code=201)
async def create_signal_model_version(
  request: CreateModelVersionRequest,
  user_id: ResearchUserId,
) -> ModelVersionResponse:
  try:
    result = await ResearchSignalService().create_model_version(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return ModelVersionResponse.model_validate(result)


@router.post("/signal-assets/model-versions/{model_version_id}/publish", response_model=ModelVersionResponse)
async def publish_signal_model_version(model_version_id: str, user_id: ResearchUserId) -> ModelVersionResponse:
  try:
    result = await ResearchSignalService().publish_model_version(user_id, model_version_id)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  if result is None:
    raise HTTPException(status_code=404, detail="模型版本不存在或不可发布")
  return ModelVersionResponse.model_validate(result)


@router.get("/signal-assets/factor-definitions", response_model=list[FactorDefinitionResponse])
async def list_signal_factor_definitions(user_id: ResearchUserId) -> list[FactorDefinitionResponse]:
  rows = await ResearchSignalService().list_factor_definitions(user_id)
  return [FactorDefinitionResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/factor-definitions", response_model=FactorDefinitionResponse, status_code=201)
async def create_signal_factor_definition(
  request: CreateFactorDefinitionRequest,
  user_id: ResearchUserId,
) -> FactorDefinitionResponse:
  try:
    result = await ResearchSignalService().create_factor_definition(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return FactorDefinitionResponse.model_validate(result)


@router.post("/signal-assets/factor-definitions/{factor_definition_id}/publish", response_model=FactorDefinitionResponse)
async def publish_signal_factor_definition(factor_definition_id: str, user_id: ResearchUserId) -> FactorDefinitionResponse:
  result = await ResearchSignalService().publish_factor_definition(user_id, factor_definition_id)
  if result is None:
    raise HTTPException(status_code=404, detail="因子定义不存在或不可发布")
  return FactorDefinitionResponse.model_validate(result)


@router.get("/signal-assets/factor-value-datasets", response_model=list[FactorValueDatasetResponse])
async def list_signal_factor_value_datasets(user_id: ResearchUserId) -> list[FactorValueDatasetResponse]:
  rows = await ResearchSignalService().list_factor_value_datasets(user_id)
  return [FactorValueDatasetResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/factor-value-datasets", response_model=FactorValueDatasetResponse, status_code=201)
async def compute_signal_factor_values(
  request: ComputeFactorValuesRequest,
  user_id: ResearchUserId,
) -> FactorValueDatasetResponse:
  try:
    result = await ResearchSignalService().compute_factor_values(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return FactorValueDatasetResponse.model_validate(result)


@router.get("/signal-assets/factor-value-datasets/{factor_value_dataset_id}/records", response_model=list[FactorValueRecordResponse])
async def list_signal_factor_value_records(
  factor_value_dataset_id: str,
  user_id: ResearchUserId,
  limit: int = Query(default=1_000, ge=1, le=5_000),
) -> list[FactorValueRecordResponse]:
  try:
    rows = await ResearchSignalService().list_factor_value_records(user_id, factor_value_dataset_id, limit)
  except ValueError as error:
    raise HTTPException(status_code=404, detail=str(error)) from error
  return [FactorValueRecordResponse.model_validate(row) for row in rows]


@router.get(
  "/signal-assets/factor-value-datasets/{factor_value_dataset_id}/price-preview",
  response_model=list[FactorPricePreviewResponse],
)
async def get_signal_factor_price_preview(
  factor_value_dataset_id: str,
  user_id: ResearchUserId,
  limit: int = Query(default=1_000, ge=1, le=5_000),
) -> list[FactorPricePreviewResponse]:
  try:
    rows = await ResearchSignalService().list_factor_price_preview(
      user_id,
      factor_value_dataset_id,
      limit,
    )
  except ValueError as error:
    raise HTTPException(status_code=404, detail=str(error)) from error
  return [FactorPricePreviewResponse.model_validate(row) for row in rows]


@router.get("/signal-assets/prediction-datasets", response_model=list[PredictionDatasetResponse])
async def list_signal_prediction_datasets(user_id: ResearchUserId) -> list[PredictionDatasetResponse]:
  rows = await ResearchSignalService().list_prediction_datasets(user_id)
  return [PredictionDatasetResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/prediction-datasets", response_model=PredictionDatasetResponse, status_code=201)
async def create_signal_prediction_dataset(
  request: CreatePredictionDatasetRequest,
  user_id: ResearchUserId,
) -> PredictionDatasetResponse:
  try:
    result = await ResearchSignalService().create_prediction_dataset(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return PredictionDatasetResponse.model_validate(result)


@router.post("/signal-assets/prediction-datasets/{prediction_dataset_id}/records", status_code=202)
async def append_signal_prediction_records(
  prediction_dataset_id: str,
  request: AppendPredictionRecordsRequest,
  user_id: ResearchUserId,
) -> dict[str, int]:
  try:
    accepted = await ResearchSignalService().append_prediction_records(user_id, prediction_dataset_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return {"accepted": accepted}


@router.post("/signal-assets/prediction-datasets/{prediction_dataset_id}/run", status_code=202)
async def run_signal_prediction_dataset(
  prediction_dataset_id: str,
  request: RunPredictionDatasetRequest,
  user_id: ResearchUserId,
) -> dict[str, int]:
  try:
    return await ResearchSignalService().run_prediction_dataset(user_id, prediction_dataset_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error


@router.post("/signal-assets/prediction-datasets/{prediction_dataset_id}/evaluations", status_code=202)
async def set_signal_prediction_evaluations(
  prediction_dataset_id: str,
  request: SetPredictionEvaluationsRequest,
  user_id: ResearchUserId,
) -> dict[str, int]:
  try:
    accepted = await ResearchSignalService().set_prediction_evaluations(user_id, prediction_dataset_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return {"accepted": accepted}


@router.get("/signal-assets/prediction-datasets/{prediction_dataset_id}/metrics", response_model=PredictionMetricsResponse)
async def get_signal_prediction_metrics(
  prediction_dataset_id: str,
  user_id: ResearchUserId,
) -> PredictionMetricsResponse:
  try:
    result = await ResearchSignalService().get_prediction_metrics(user_id, prediction_dataset_id)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return PredictionMetricsResponse.model_validate(result)


@router.get("/signal-assets/signal-datasets", response_model=list[SignalDatasetResponse])
async def list_research_signal_datasets(user_id: ResearchUserId) -> list[SignalDatasetResponse]:
  rows = await ResearchSignalService().list_signal_datasets(user_id)
  return [SignalDatasetResponse.model_validate(row) for row in rows]


@router.post("/signal-assets/signal-datasets", response_model=SignalDatasetResponse, status_code=201)
async def build_research_signal_dataset(
  request: CreateSignalDatasetRequest,
  user_id: ResearchUserId,
) -> SignalDatasetResponse:
  try:
    result = await ResearchSignalService().build_signal_dataset(user_id, request)
  except ValueError as error:
    raise HTTPException(status_code=422, detail=str(error)) from error
  return SignalDatasetResponse.model_validate(result)


@router.get("/signal-assets/signal-datasets/{signal_dataset_id}/records", response_model=list[SignalRecordResponse])
async def list_research_signal_records(
  signal_dataset_id: str,
  user_id: ResearchUserId,
  limit: int = Query(default=500, ge=1, le=5_000),
) -> list[SignalRecordResponse]:
  try:
    rows = await ResearchSignalService().list_signal_records(user_id, signal_dataset_id, limit)
  except ValueError as error:
    raise HTTPException(status_code=404, detail=str(error)) from error
  return [SignalRecordResponse.model_validate(row) for row in rows]


@router.get("/signal-assets/backtest-links", response_model=list[BacktestLinkResponse])
async def list_research_backtest_links(
  user_id: ResearchUserId,
  limit: int = Query(default=100, ge=1, le=500),
) -> list[BacktestLinkResponse]:
  rows = await ResearchSignalService().list_backtest_links(user_id, limit)
  return [BacktestLinkResponse.model_validate(row) for row in rows]
