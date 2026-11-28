"""Application service that publishes immutable trend-strength snapshots."""

from __future__ import annotations

from datetime import date
from typing import Any

from src.server.services.stock_selection_lifecycle_sync_service import (
  StockSelectionLifecycleSyncService,
)
from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.stock_selection_review_service import StockSelectionReviewService
from src.server.services.stock_selection_watch_service import StockSelectionWatchService
from src.server.services.trend_strength_strategy import TrendStrengthStrategy


class StockSelectionService:
  """Run V1 once per trade date and preserve every evaluation result."""

  def __init__(self) -> None:
    self._repository = StockSelectionRepository()
    self._strategy = TrendStrengthStrategy()
    self._watch_service = StockSelectionWatchService(self._repository)
    self._review_service = StockSelectionReviewService(self._repository)
    self._lifecycle_service = StockSelectionLifecycleSyncService(
      self._repository, self._watch_service, self._review_service,
    )

  async def run(self, trade_date: date) -> dict[str, Any]:
    st_filter = {
      "mode": "plain_st_only",
      "automatic_filter": True,
      "warning": "ST自动排除，*ST按技术形态参与",
    }
    price_health = await self._repository.daily_price_health(trade_date)
    if not price_health["ready"]:
      raise RuntimeError(
        f"Daily price data is incomplete or invalid for {trade_date}: {price_health}"
      )
    st_health = await self._repository.st_sync_health(trade_date)
    if not st_health["ready"]:
      st_filter["warning"] += "；历史状态源过期，缺口日期回退证券主表名称"
    st_filter["history_ready"] = bool(st_health["ready"])
    completed = await self._repository.completed_run(trade_date)
    if completed:
      watch_result, review_result, lifecycle_result = await self._sync_related(
        completed, trade_date,
      )
      return {
        "status": "completed",
        "run_id": completed,
        "st_filter": st_filter,
        "watch_pool": watch_result,
        "daily_review": review_result,
        "lifecycle_replay": lifecycle_result,
      }
    histories = await self._repository.load_histories(trade_date)
    hs300 = await self._repository.load_hs300(trade_date)
    if len(hs300) < 61:
      raise RuntimeError("HS300 history is insufficient for RS60")
    evaluations = self._strategy.evaluate(histories, hs300)
    run_id = await self._repository.create_run(
      trade_date,
      {
        "universe_count": len(histories),
        "hs300_bars": len(hs300),
        "daily_price": price_health,
        "st_history": st_health,
        "st_filter": st_filter,
      },
      {
        "strategy_version": self._strategy.version,
        "st_filter_mode": "plain_st_only",
      },
    )
    await self._repository.persist(run_id, evaluations)
    await self._repository.complete(run_id, evaluations)
    watch_result, review_result, lifecycle_result = await self._sync_related(
      run_id, trade_date,
    )
    settled_count = await self._repository.settle_event_outcomes(trade_date)
    return {
      "status": "completed",
      "run_id": run_id,
      "candidate_count": sum(item.candidate for item in evaluations),
      "st_filter": st_filter,
      "watch_pool": watch_result,
      "daily_review": review_result,
      "lifecycle_replay": lifecycle_result,
      "settled_outcome_count": settled_count,
    }

  async def _sync_related(
    self, run_id: str, trade_date: date,
  ) -> tuple[dict[str, int], dict[str, int], dict[str, dict[str, int]]]:
    watch_result = await self._watch_service.sync(run_id, trade_date)
    review_result = await self._review_service.sync(run_id, trade_date)
    lifecycle_result = await self._lifecycle_service.reconcile(
      self._strategy.version, trade_date,
    )
    return watch_result, review_result, lifecycle_result
