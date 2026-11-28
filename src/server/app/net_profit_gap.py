"""Read-only endpoints for the net-profit-gap strategy."""

from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query

from src.server.services.net_profit_gap_repository import NetProfitGapRepository


router = APIRouter(prefix="/api/v1/net-profit-gap", tags=["Net Profit Gap Strategy"])


async def _run_or_404() -> tuple[NetProfitGapRepository, dict[str, Any]]:
  repository = NetProfitGapRepository()
  run = await repository.latest_run()
  if run is None:
    raise HTTPException(status_code=404, detail="No completed net-profit-gap research result")
  return repository, run


@router.get("/overview")
async def overview() -> dict[str, Any]:
  repository, run = await _run_or_404()
  run_id = str(run["research_run_id"])
  recommended = str(run["recommended_variant"])
  variants = await repository.overview_variants(run_id, recommended)
  windows = await repository.windows(run_id, recommended)
  coverage = await repository.coverage()
  return {
    "run": run,
    "recommended_variant": recommended,
    "variants": variants,
    "yearly_results": windows,
    "data_coverage": coverage,
  }


@router.get("/parameters")
async def parameters(
  group: Literal["signal", "exit", "entry", "portfolio", "final"] = Query(default="final"),
  limit: int = Query(default=30, ge=1, le=200),
) -> dict[str, Any]:
  repository, run = await _run_or_404()
  rows = await repository.variants(str(run["research_run_id"]), group, limit)
  return {"group": group, "variants": rows, "count": len(rows)}


@router.get("/signals")
async def signals(
  reaction_date: date | None = Query(default=None),
  limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
  repository, run = await _run_or_404()
  resolved_request_date = reaction_date or run["end_date"]
  resolved_date, rows = await repository.signals(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
    resolved_request_date,
    limit,
  )
  return {"reaction_date": resolved_date, "signals": rows, "count": len(rows)}


@router.get("/snapshots")
async def snapshots(limit: int = Query(default=72, ge=1, le=200)) -> dict[str, Any]:
  repository, _ = await _run_or_404()
  rows = await repository.snapshots(limit)
  return {"snapshots": rows, "count": len(rows)}


@router.get("/trades")
async def trades(limit: int = Query(default=100, ge=1, le=500)) -> dict[str, Any]:
  repository, run = await _run_or_404()
  rows = await repository.trades(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
    limit,
  )
  return {"trades": rows, "count": len(rows)}


@router.get("/nav")
async def nav() -> dict[str, Any]:
  repository, run = await _run_or_404()
  rows = await repository.nav(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
  )
  return {"nav": rows, "count": len(rows)}
