"""Reconcile derived watch and review state after strategy snapshot rebuilds."""

from __future__ import annotations

from datetime import date
from typing import Any, Protocol

from src.server.services.stock_selection_repository import StockSelectionRepository
from src.server.services.stock_selection_review_service import StockSelectionReviewService
from src.server.services.stock_selection_watch_service import StockSelectionWatchService


class _Repository(Protocol):
  async def completed_runs_for_version(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]: ...

  async def watch_replay_required(
    self, strategy_version: str, as_of: date,
  ) -> bool: ...

  async def active_watches(self) -> list[dict[str, Any]]: ...

  async def close_watch(
    self,
    watch: dict[str, Any],
    end_date: date,
    end_reason: str,
    end_detail: str | None,
    ended_by: str,
    final_snapshot: dict[str, Any] | None = None,
  ) -> None: ...

  async def daily_review_runs_needing_sync(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]: ...

  async def revalidate_simulated_entries(
    self, strategy_version: str,
  ) -> dict[str, int]: ...


class _WatchService(Protocol):
  async def sync(self, run_id: str, trade_date: date) -> dict[str, int]: ...


class _ReviewService(Protocol):
  async def sync(self, run_id: str, trade_date: date) -> dict[str, int]: ...


class StockSelectionLifecycleSyncService:
  """Replay derived state only when current-version snapshots are uncovered."""

  def __init__(
    self,
    repository: _Repository | None = None,
    watch_service: _WatchService | None = None,
    review_service: _ReviewService | None = None,
  ) -> None:
    concrete_repository = repository or StockSelectionRepository()
    self._repository = concrete_repository
    self._watch_service = watch_service or StockSelectionWatchService(
      concrete_repository,
    )
    self._review_service = review_service or StockSelectionReviewService(
      concrete_repository,
    )

  async def reconcile(
    self, strategy_version: str, as_of: date,
  ) -> dict[str, dict[str, int]]:
    runs = await self._repository.completed_runs_for_version(strategy_version, as_of)
    watch_totals = _watch_totals()
    watch_replayed = bool(runs) and await self._repository.watch_replay_required(
      strategy_version, as_of,
    )
    if watch_replayed:
      watch_totals = await self._replay_watches(runs, strategy_version, as_of)
    review_runs = await self._repository.daily_review_runs_needing_sync(
      strategy_version, as_of,
    )
    review_totals = await self._sync_reviews(review_runs)
    entry_totals = {"total": 0, "valid": 0, "excluded": 0}
    if watch_replayed or review_runs:
      entry_totals = await self._repository.revalidate_simulated_entries(
        strategy_version,
      )
    return {
      "watch_pool": watch_totals,
      "daily_review": review_totals,
      "simulated_entries": entry_totals,
    }

  async def _replay_watches(
    self,
    runs: list[dict[str, Any]],
    strategy_version: str,
    as_of: date,
  ) -> dict[str, int]:
    totals = _watch_totals()
    active = await self._repository.active_watches()
    for watch in active:
      await self._repository.close_watch(
        watch,
        as_of,
        "SUPERSEDED",
        f"{strategy_version}历史快照重放",
        "system_strategy_replay",
      )
    totals["superseded"] = len(active)
    for run in runs:
      result = await self._watch_service.sync(
        str(run["run_id"]), run["trade_date"],
      )
      _merge_counts(totals, result)
      totals["replayed_runs"] += 1
    return totals

  async def _sync_reviews(
    self, runs: list[dict[str, Any]],
  ) -> dict[str, int]:
    totals = _review_totals()
    for run in runs:
      result = await self._review_service.sync(
        str(run["run_id"]), run["trade_date"],
      )
      _merge_counts(totals, result)
      totals["synced_runs"] += 1
    return totals


def _watch_totals() -> dict[str, int]:
  return {
    "replayed_runs": 0,
    "superseded": 0,
    "created": 0,
    "breakouts": 0,
    "updated": 0,
    "closed": 0,
  }


def _review_totals() -> dict[str, int]:
  return {
    "synced_runs": 0,
    "features": 0,
    "variants": 0,
    "signals": 0,
    "entered": 0,
    "daily_returns": 0,
    "settled": 0,
  }


def _merge_counts(totals: dict[str, int], values: dict[str, int]) -> None:
  for key, value in values.items():
    if key in totals:
      totals[key] += value
