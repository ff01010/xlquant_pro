"""Service-only signal delivery endpoints for backtest consumption."""

from __future__ import annotations

from datetime import date

from fastapi import APIRouter, HTTPException, Query

from src.server.models.research_signals import (
  BacktestLinkResponse,
  BacktestLinkUpsertRequest,
  SignalDatasetResponse,
  SignalRecordPageResponse,
  SignalRecordResponse,
)
from src.server.services.research_signal_service import ResearchSignalService
from src.server.utils.api import CurrentUserId

router = APIRouter(prefix="/internal/v1", tags=["Research Signal Internal"])


@router.post("/backtest-links", response_model=BacktestLinkResponse)
async def upsert_backtest_link(
  request: BacktestLinkUpsertRequest,
  _user_id: CurrentUserId,
) -> BacktestLinkResponse:
  try:
    result = await ResearchSignalService().upsert_backtest_link(request)
  except ValueError as error:
    raise HTTPException(status_code=409, detail=str(error)) from error
  return BacktestLinkResponse.model_validate(result)


@router.get("/signal-datasets", response_model=list[SignalDatasetResponse])
async def list_signal_datasets(user_id: CurrentUserId) -> list[SignalDatasetResponse]:
  rows = await ResearchSignalService().list_signal_datasets(user_id)
  return [SignalDatasetResponse.model_validate(row) for row in rows if row["status"] == "published"]


@router.get("/signal-datasets/{signal_dataset_id}/manifest", response_model=SignalDatasetResponse)
async def get_signal_manifest(signal_dataset_id: str, user_id: CurrentUserId) -> SignalDatasetResponse:
  result = await ResearchSignalService().get_signal_dataset(user_id, signal_dataset_id)
  if result is None or result["status"] != "published":
    raise HTTPException(status_code=404, detail="已发布信号数据集不存在或无权访问")
  return SignalDatasetResponse.model_validate(result)


@router.get("/signal-datasets/{signal_dataset_id}/signals", response_model=SignalRecordPageResponse)
async def list_signal_rows(
  signal_dataset_id: str,
  user_id: CurrentUserId,
  limit: int = Query(default=1_000, ge=1, le=5_000),
  cursor: int = Query(default=0, ge=0),
  instrument: str | None = None,
  timeframe: str | None = None,
  start_date: date | None = None,
  end_date: date | None = None,
) -> SignalRecordPageResponse:
  try:
    rows, has_next = await ResearchSignalService().list_signal_records(
      user_id, signal_dataset_id, limit, cursor, instrument, timeframe, start_date, end_date,
    )
  except ValueError as error:
    raise HTTPException(status_code=404, detail=str(error)) from error
  return SignalRecordPageResponse(
    rows=[SignalRecordResponse.model_validate(row) for row in rows],
    next_cursor=str(cursor + len(rows)) if has_next else None,
  )
