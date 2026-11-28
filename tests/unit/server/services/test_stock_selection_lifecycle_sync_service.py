from datetime import date
from typing import Any

import pytest

from src.server.services.stock_selection_lifecycle_sync_service import (
  StockSelectionLifecycleSyncService,
)


@pytest.mark.asyncio
async def test_reconcile_replays_historical_watches_and_reviews_in_date_order() -> None:
  runs = [
    {"run_id": "run-1", "trade_date": date(2026, 10, 9)},
    {"run_id": "run-2", "trade_date": date(2026, 10, 12)},
  ]
  repository = _Repository(runs, watch_replay_required=True)
  watch_service = _WatchService()
  review_service = _ReviewService()
  service = StockSelectionLifecycleSyncService(
    repository, watch_service, review_service,
  )

  result = await service.reconcile("v1.13", date(2026, 10, 12))

  assert repository.closed == [
    (
      "old-watch",
      date(2026, 10, 12),
      "SUPERSEDED",
      "v1.13历史快照重放",
      "system_strategy_replay",
    ),
  ]
  assert watch_service.calls == [
    ("run-1", date(2026, 10, 9)),
    ("run-2", date(2026, 10, 12)),
  ]
  assert review_service.calls == [("run-1", date(2026, 10, 9))]
  assert repository.revalidated_versions == ["v1.13"]
  assert result["watch_pool"]["replayed_runs"] == 2
  assert result["daily_review"]["synced_runs"] == 1


@pytest.mark.asyncio
async def test_reconcile_is_noop_when_lifecycle_sources_are_current() -> None:
  runs = [{"run_id": "run-1", "trade_date": date(2026, 10, 12)}]
  repository = _Repository(runs, watch_replay_required=False)
  repository.review_runs = []
  watch_service = _WatchService()
  review_service = _ReviewService()
  service = StockSelectionLifecycleSyncService(
    repository, watch_service, review_service,
  )

  result = await service.reconcile("v1.13", date(2026, 10, 12))

  assert repository.closed == []
  assert watch_service.calls == []
  assert review_service.calls == []
  assert repository.revalidated_versions == []
  assert result["watch_pool"]["replayed_runs"] == 0
  assert result["daily_review"]["synced_runs"] == 0


class _Repository:
  def __init__(
    self,
    runs: list[dict[str, Any]],
    watch_replay_required: bool,
  ) -> None:
    self.runs = runs
    self.requires_watch_replay = watch_replay_required
    self.review_runs = runs[:1]
    self.closed: list[tuple[str, date, str, str, str]] = []
    self.revalidated_versions: list[str] = []

  async def completed_runs_for_version(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]:
    assert strategy_version == "v1.13"
    assert as_of == date(2026, 10, 12)
    return self.runs

  async def watch_replay_required(
    self, strategy_version: str, as_of: date,
  ) -> bool:
    assert strategy_version == "v1.13"
    assert as_of == date(2026, 10, 12)
    return self.requires_watch_replay

  async def active_watches(self) -> list[dict[str, Any]]:
    return [{"watch_id": "old-watch"}]

  async def close_watch(
    self,
    watch: dict[str, Any],
    end_date: date,
    end_reason: str,
    end_detail: str,
    ended_by: str,
    final_snapshot: dict[str, Any] | None = None,
  ) -> None:
    assert final_snapshot is None
    self.closed.append((
      str(watch["watch_id"]), end_date, end_reason, end_detail, ended_by,
    ))

  async def daily_review_runs_needing_sync(
    self, strategy_version: str, as_of: date,
  ) -> list[dict[str, Any]]:
    assert strategy_version == "v1.13"
    assert as_of == date(2026, 10, 12)
    return self.review_runs

  async def revalidate_simulated_entries(
    self, strategy_version: str,
  ) -> dict[str, int]:
    self.revalidated_versions.append(strategy_version)
    return {"total": 2, "valid": 1, "excluded": 1}


class _WatchService:
  def __init__(self) -> None:
    self.calls: list[tuple[str, date]] = []

  async def sync(self, run_id: str, trade_date: date) -> dict[str, int]:
    self.calls.append((run_id, trade_date))
    return {"created": 1, "breakouts": 0, "updated": 1, "closed": 0}


class _ReviewService:
  def __init__(self) -> None:
    self.calls: list[tuple[str, date]] = []

  async def sync(self, run_id: str, trade_date: date) -> dict[str, int]:
    self.calls.append((run_id, trade_date))
    return {
      "features": 1,
      "variants": 12,
      "signals": 0,
      "entered": 0,
      "daily_returns": 0,
      "settled": 0,
    }
