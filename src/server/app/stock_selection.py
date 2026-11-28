"""Read-only API for persisted stock-selection snapshots."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from src.server.services.stock_selection_event_study import HORIZONS
from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.stock_selection_watch_service import StockSelectionWatchService

router = APIRouter(prefix="/api/v1/stock-selection", tags=["Stock Selection"])
_HORIZON_SET = frozenset(HORIZONS)


class WatchEntryRequest(BaseModel):
  note: str | None = Field(default=None, max_length=500)


@router.get("/latest")
async def latest() -> dict:
  result = await StockSelectionRepository().latest()
  if result is None:
    raise HTTPException(status_code=404, detail="No completed stock-selection snapshot")
  return result


@router.get("/results")
async def results(
  candidate_only: bool = Query(default=True),
  limit: int = Query(default=50, ge=1, le=500),
  trade_date: date | None = Query(default=None),
) -> dict:
  repository = StockSelectionRepository()
  run = await repository.snapshot(trade_date)
  if run is None:
    raise HTTPException(status_code=404, detail="No completed stock-selection snapshot for the requested date")
  rows = await repository.results(str(run["run_id"]), candidate_only, limit)
  return {"run": run, "results": rows, "count": len(rows)}


@router.get("/snapshots")
async def snapshots(limit: int = Query(default=120, ge=1, le=500)) -> dict:
  rows = await StockSelectionRepository().snapshots(limit)
  return {"快照": rows, "数量": len(rows)}


@router.get("/watch")
async def watch_pool() -> dict:
  rows = await StockSelectionRepository().active_watches()
  return {"观察池": rows, "数量": len(rows)}


@router.get("/watch/history/{stock_code}")
async def watch_history(
  stock_code: str,
  limit: int = Query(default=50, ge=1, le=200),
) -> dict:
  rows = await StockSelectionRepository().watch_history(stock_code.upper(), limit)
  return {"历史": rows, "数量": len(rows)}


@router.post("/watch/{watch_id}/entry")
async def mark_watch_entry(watch_id: str, request: WatchEntryRequest) -> dict:
  watch = await StockSelectionWatchService().mark_entry(watch_id, request.note)
  if watch is None:
    raise HTTPException(status_code=404, detail="Active watch record was not found")
  return {"状态": "已结束", "结束原因": "ENTRY", "观察记录": watch}


@router.get("/research/event-study")
async def event_study() -> dict:
  """Return settled observational results; it is not a point-in-time backtest."""
  rows = await StockSelectionRepository().event_study_summary()
  return {
    "研究状态": "观察性事件研究",
    "限制": "未使用历史时点股票池与历史ST/退市状态，不得用于正式参数校准。",
    "入场规则": "信号日后首个交易日开盘价",
    "观察期": list(HORIZONS),
    "结果": rows,
  }


@router.get("/research/outcomes/history")
async def event_outcome_history(
  horizon_days: int = Query(ge=3, le=20),
  limit: int = Query(default=50, ge=1, le=200),
  offset: int = Query(default=0, ge=0),
) -> dict:
  _validate_horizon(horizon_days)
  rows, total = await StockSelectionRepository().event_outcome_history(
    horizon_days,
    limit,
    offset,
  )
  return {
    "观察期": horizon_days,
    "口径": (
      "首次放量突破信号日收盘进入；仅D1检查2%止损，触发后按实际离场价结算全部观察期；"
      "D1未触发则持有至对应观察期，持仓期间信号不重复入场；累计收益已扣交易成本。"
    ),
    "排序": "累计净收益率从高到低",
    "历史": rows,
    "数量": len(rows),
    "总数": total,
    "分页": {"limit": limit, "offset": offset},
  }


@router.get("/research/status")
async def research_status() -> dict:
  """Return settlement progress and the latest immutable Stage B evidence."""
  return await StockSelectionRepository().research_status()


@router.get("/research/factors/latest")
async def latest_factor_study(study_key: str | None = Query(default=None)) -> dict:
  result = await StockSelectionRepository().latest_factor_study(study_key)
  if result is None:
    raise HTTPException(status_code=404, detail="No completed factor study")
  return result


@router.get("/research/daily-reviews")
async def daily_reviews(limit: int = Query(default=60, ge=1, le=365)) -> dict:
  rows = await StockSelectionRepository().daily_review_summaries(limit)
  return {"复盘": rows, "数量": len(rows)}


@router.get("/research/daily-performance")
async def daily_performance() -> dict:
  """Return the latest equal-weight performance of active 20-day positions."""
  return await StockSelectionRepository().simulation_daily_performance()


@router.get("/research/simulated-entries")
async def simulated_entries(
  trade_date: date | None = Query(default=None),
  limit: int = Query(default=200, ge=1, le=500),
  horizon_days: int = Query(default=20, ge=3, le=20),
) -> dict:
  _validate_horizon(horizon_days)
  rows = await StockSelectionRepository().simulated_entries(trade_date, limit, horizon_days)
  return {"模拟买点": rows, "数量": len(rows)}


@router.get("/research/simulated-summary")
async def simulated_summary(horizon_days: int = Query(default=20, ge=3, le=20)) -> dict:
  _validate_horizon(horizon_days)
  rows = await StockSelectionRepository().simulated_entry_summary(horizon_days)
  return {"观察期": horizon_days, "规则汇总": rows}


@router.get("/research/counterfactual-assessment")
async def counterfactual_assessment(horizon_days: int = Query(default=20, ge=3, le=20)) -> dict:
  _validate_horizon(horizon_days)
  rows = await StockSelectionRepository().counterfactual_assessments(horizon_days)
  return {
    "观察期": horizon_days,
    "口径": "全市场时点特征、次日开盘、统一成本与五个未见窗口；仅供人工复核。",
    "参数结论": rows,
  }


@router.get("/research/short-position")
async def short_position(horizon_days: int = Query(default=20, ge=3, le=20)) -> dict:
  _validate_horizon(horizon_days)
  rows = await StockSelectionRepository().short_position_results(horizon_days)
  return {
    "观察期": horizon_days,
    "口径": "仅在 V1.1 基线趋势候选内研究短周期位置，不改变趋势硬条件。",
    "位置分组": rows,
  }


@router.get("/research/entry-parameter-assessment")
async def entry_parameter_assessment(horizon_days: int = Query(default=20, ge=3, le=20)) -> dict:
  _validate_horizon(horizon_days)
  rows = await StockSelectionRepository().entry_parameter_assessments(horizon_days)
  return {
    "观察期": horizon_days,
    "口径": "同类买点按 T+1 开盘、统一成本和五个未见窗口比较；未触发记录保留在覆盖率中。",
    "买点结论": rows,
  }


def _validate_horizon(horizon_days: int) -> None:
  if horizon_days not in _HORIZON_SET:
    supported = ", ".join(str(value) for value in HORIZONS)
    raise HTTPException(
      status_code=422,
      detail=f"horizon_days must be one of {supported}",
    )
