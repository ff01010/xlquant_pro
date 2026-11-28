from datetime import datetime
from unittest.mock import AsyncMock

import pytest

from src.server.services.global_index_snapshot_service import (
  GlobalIndexSnapshotService,
  SCHEDULED_JOBS,
  SHANGHAI,
)


class SnapshotSource:
  def __init__(self) -> None:
    self.calls: list[list[str]] = []

  async def get_snapshots(self, symbols: list[str], asset_type: str) -> list[dict]:
    self.calls.append(symbols)
    return [
      {
        "symbol": "^N225",
        "price": 41000.0,
        "previous_close": 40900.0,
        "change": 100.0,
        "change_percent": 0.2445,
      }
    ]


class Cache:
  async def acquire_lock(self, key: str, token: str, ttl_ms: int) -> bool:
    return True

  async def release_lock(self, key: str, token: str) -> None:
    return None

  async def set(self, key: str, value: dict, ttl: int) -> bool:
    return True


@pytest.mark.asyncio
async def test_collect_job_persists_success_and_failed_symbols() -> None:
  service = GlobalIndexSnapshotService(source=SnapshotSource(), cache=Cache())
  service._append_snapshot = AsyncMock(return_value=True)
  service._cache_latest = AsyncMock()
  job = SCHEDULED_JOBS[1]

  written = await service.collect_job(job, datetime(2026, 7, 29, 8, 30, tzinfo=SHANGHAI))

  assert written == 2
  assert service._source.calls == [["^N225", "^KS11"], ["^KS11"]]
  assert service._append_snapshot.await_count == 2
  first = service._append_snapshot.await_args_list[0].kwargs
  second = service._append_snapshot.await_args_list[1].kwargs
  assert first["symbol"] == "^N225"
  assert first["quote"]["price"] == 41000.0
  assert second["symbol"] == "^KS11"
  assert second["quote"] is None
  assert "no valid quote" in second["error"]
  service._cache_latest.assert_awaited_once()


def test_next_job_skips_weekends() -> None:
  service = GlobalIndexSnapshotService(source=SnapshotSource(), cache=Cache())

  run_at, job = service._next_job(datetime(2026, 8, 1, 10, 0, tzinfo=SHANGHAI))

  assert run_at == datetime(2026, 8, 3, 4, 0, tzinfo=SHANGHAI)
  assert job.name == "us_close"
