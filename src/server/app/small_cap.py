"""Read-only endpoints for the independent small-cap strategy."""

from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, HTTPException, Query

from src.server.services.small_cap_repository import SmallCapRepository

router = APIRouter(prefix="/api/v1/small-cap", tags=["Small Cap Strategy"])


async def _run_or_404() -> tuple[SmallCapRepository, dict[str, Any]]:
  repository = SmallCapRepository()
  run = await repository.latest_validated_run()
  if run is None or not run.get("recommended_variant"):
    raise HTTPException(status_code=404, detail="No validated small-cap research result")
  return repository, run


@router.get("/overview")
async def overview() -> dict[str, Any]:
  repository, run = await _run_or_404()
  recommended = str(run["recommended_variant"])
  comparison_keys = [
    recommended,
    "secondary__baseline_n50",
    "secondary__naive_n20",
    "secondary__n20__rank_low_atr",
  ]
  variants = await repository.variant_results(str(run["research_run_id"]), comparison_keys)
  windows = await repository.window_results(str(run["research_run_id"]), recommended)
  return {
    "run": run,
    "recommended_variant": recommended,
    "variants": variants,
    "yearly_results": windows,
  }


@router.get("/snapshots")
async def snapshots(limit: int = Query(default=72, ge=1, le=120)) -> dict[str, Any]:
  repository, run = await _run_or_404()
  rows = await repository.snapshots(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
    limit,
  )
  return {"snapshots": rows, "count": len(rows)}


@router.get("/selections")
async def selections(signal_date: date | None = Query(default=None)) -> dict[str, Any]:
  repository, run = await _run_or_404()
  resolved_date, rows = await repository.selections(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
    signal_date,
  )
  return {"signal_date": resolved_date, "selections": rows, "count": len(rows)}


@router.get("/nav")
async def nav() -> dict[str, Any]:
  repository, run = await _run_or_404()
  rows = await repository.nav(
    str(run["research_run_id"]),
    str(run["recommended_variant"]),
  )
  return {"nav": rows, "count": len(rows)}
